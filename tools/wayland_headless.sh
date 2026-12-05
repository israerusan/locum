#!/usr/bin/env bash
# Run a command inside a private, headless Wayland session: GNOME Shell (mutter) or KWin,
# with its own D-Bus session, accessibility bus, PipeWire and xdg-desktop-portal.
#
#   tools/wayland_headless.sh gnome                 # the live Wayland tests on GNOME
#   tools/wayland_headless.sh kde                   # ... on KDE
#   tools/wayland_headless.sh gnome locum info      # any other command
#
# Nothing of the desktop session you are sitting at is used or touched: the compositor
# draws to a virtual monitor nobody sees, and input goes to that compositor only.
#
# Needs: dbus, pipewire, wireplumber, at-spi2-core, xdg-desktop-portal, and
#   gnome: gnome-shell (48 or later, for gdctl), xdg-desktop-portal-gnome
#   kde:   kwin, xdg-desktop-portal-kde
# and, for the tests, PyGObject with GTK 4, jeepney and wl-clipboard.
#
# Environment:
#   LOCUM_HEADLESS_MONITOR   monitor size, default 1280x800 (the tests need at least that
#                            many logical pixels: 2560x1600 at scale 2)
#   LOCUM_HEADLESS_SCALE     monitor scale, e.g. 2 or 1.5 (default 1)
#   LOCUM_HEADLESS_LAYOUT    gnome only: logical (default) or physical layout mode
#   LOCUM_HEADLESS_LOG       directory for the session's logs (default: a temporary one)
set -u

desktop=${1:-}
case $desktop in
    gnome | kde) shift ;;
    *) echo "usage: $0 gnome|kde [command ...]" >&2; exit 2 ;;
esac
[ $# -gt 0 ] || set -- python -m pytest tests/acceptance/test_wayland_live.py -v

if [ -z "${LOCUM_HEADLESS_INNER:-}" ]; then
    # Outer call: a runtime directory and a session bus of our own, then run this script in them.
    runtime=$(mktemp -d "${TMPDIR:-/tmp}/locum-wayland.XXXXXX")
    chmod 700 "$runtime"
    export LOCUM_HEADLESS_INNER=1 XDG_RUNTIME_DIR=$runtime
    export LOCUM_HEADLESS_LOG=${LOCUM_HEADLESS_LOG:-$runtime/log}
    mkdir -p "$LOCUM_HEADLESS_LOG"
    unset DISPLAY WAYLAND_DISPLAY DBUS_SESSION_BUS_ADDRESS AT_SPI_BUS_ADDRESS XDG_SESSION_ID
    dbus-run-session -- "$0" "$desktop" "$@"
    status=$?
    [ $status -eq 0 ] || echo "session logs: $LOCUM_HEADLESS_LOG" >&2
    [ "$LOCUM_HEADLESS_LOG" != "$runtime/log" ] || [ $status -ne 0 ] || rm -rf "$runtime"
    exit $status
fi

log=$LOCUM_HEADLESS_LOG
monitor=${LOCUM_HEADLESS_MONITOR:-1280x800}
scale=${LOCUM_HEADLESS_SCALE:-}
trap 'kill $(jobs -p) 2>/dev/null' EXIT

export XDG_SESSION_TYPE=wayland WAYLAND_DISPLAY=wayland-locum GTK_A11Y=atspi QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1
vars="XDG_SESSION_TYPE WAYLAND_DISPLAY GTK_A11Y QT_LINUX_ACCESSIBILITY_ALWAYS_ON XDG_CURRENT_DESKTOP XDG_RUNTIME_DIR"
if [ "$desktop" = gnome ]; then
    export XDG_CURRENT_DESKTOP=GNOME GSETTINGS_BACKEND=memory
    vars="$vars GSETTINGS_BACKEND"
else
    export XDG_CURRENT_DESKTOP=KDE KDE_FULL_SESSION=true KDE_SESSION_VERSION=6 QT_QPA_PLATFORM=wayland
    vars="$vars KDE_FULL_SESSION KDE_SESSION_VERSION QT_QPA_PLATFORM"
fi
# Services the bus starts later (the portals, the accessibility bus) get the bus's environment.
# shellcheck disable=SC2086
dbus-update-activation-environment $vars

# GNOME Shell does not start without a system bus. In a container there is none: an empty one will do.
if [ ! -S /run/dbus/system_bus_socket ] && mkdir -p /run/dbus 2>/dev/null; then
    dbus-daemon --session --address=unix:path=/run/dbus/system_bus_socket --nofork 2>"$log/system-bus.log" &
fi

for launcher in /usr/lib/at-spi-bus-launcher /usr/libexec/at-spi-bus-launcher; do
    [ -x $launcher ] && { $launcher --launch-immediately >"$log/at-spi.log" 2>&1 & break; }
done
pipewire >"$log/pipewire.log" 2>&1 &
sleep 0.5
wireplumber >"$log/wireplumber.log" 2>&1 &

if [ "$desktop" = gnome ]; then
    gnome-shell --headless --no-x11 --virtual-monitor "$monitor" --wayland-display $WAYLAND_DISPLAY \
        >"$log/gnome-shell.log" 2>&1 &
else
    kwin_wayland --virtual --width "${monitor%x*}" --height "${monitor#*x}" ${scale:+--scale "$scale"} \
        --socket $WAYLAND_DISPLAY --no-lockscreen --no-global-shortcuts --no-kactivities >"$log/kwin.log" 2>&1 &
fi
for _ in $(seq 150); do [ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ] && break; sleep 0.1; done
[ -S "$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" ] || { echo "the compositor did not start; see $log" >&2; exit 1; }

if [ "$desktop" = gnome ]; then
    shell="org.gnome.Shell /org/gnome/Shell org.gnome.Shell"
    # shellcheck disable=SC2086
    for _ in $(seq 150); do busctl --user get-property $shell OverviewActive >/dev/null 2>&1 && break; sleep 0.2; done
    if [ -n "$scale" ]; then
        gdctl set ${LOCUM_HEADLESS_LAYOUT:+--layout-mode "$LOCUM_HEADLESS_LAYOUT"} \
            --logical-monitor --primary --monitor Meta-0 --scale "$scale" >"$log/gdctl.log" 2>&1 ||
            { echo "gdctl could not set scale $scale; see $log/gdctl.log" >&2; exit 1; }
    fi
    sleep 3
    # What the person at the screen would do once: leave the Activities overview the shell starts
    # in, and answer "Allow Apps to Take Screenshots?" with Allow (the shell's own prompt, which
    # the approval helper cannot press: it has no accessible action).
    # shellcheck disable=SC2086
    busctl --user set-property $shell OverviewActive b false
    busctl --user call org.freedesktop.impl.portal.PermissionStore /org/freedesktop/impl/portal/PermissionStore \
        org.freedesktop.impl.portal.PermissionStore SetPermission sbssas screenshot true screenshot "" 1 yes
else
    sleep 2
    # KDE's portal saves each screenshot in the Pictures folder and fails without it.
    mkdir -p "$(xdg-user-dir PICTURES 2>/dev/null || echo "$HOME/Pictures")"
fi

export LOCUM_TEST_WAYLAND=1 LOCUM_TEST_WAYLAND_APPROVE=atspi
"$@"
