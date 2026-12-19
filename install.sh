#!/usr/bin/env bash
# A4 Poster Print for GIMP 3 — installer for Linux and macOS.
#
#   ./install.sh              install (or update) for every GIMP 3 profile found
#   ./install.sh --uninstall  remove it again
#
# Works with distro packages, the Flatpak (org.gimp.GIMP), the Snap and the
# macOS app. No root needed: plug-ins live in your own GIMP profile.

set -euo pipefail

NAME="a4-poster-print"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/$NAME"
MODE="install"
[[ "${1:-}" == "--uninstall" || "${1:-}" == "-u" ]] && MODE="uninstall"

if [[ "$MODE" == "install" && ! -f "$SRC/$NAME.py" ]]; then
    echo "Can't find $SRC/$NAME.py — run this script from the unzipped folder." >&2
    exit 1
fi

# Where GIMP keeps profiles: <root>/<version>/plug-ins
roots=()
case "$(uname -s)" in
    Darwin)
        roots+=("$HOME/Library/Application Support/GIMP")
        ;;
    *)
        roots+=("${XDG_CONFIG_HOME:-$HOME/.config}/GIMP")
        roots+=("$HOME/.var/app/org.gimp.GIMP/config/GIMP")   # Flatpak
        roots+=("$HOME/snap/gimp/current/.config/GIMP")       # Snap
        ;;
esac

# GIMP version installed, e.g. "3.2", to create a profile GIMP hasn't made yet
detect_version() {
    local v=""
    if command -v flatpak >/dev/null 2>&1; then
        v="$(flatpak info org.gimp.GIMP 2>/dev/null | awk -F': *' '/Version:/{print $2; exit}')"
    fi
    if [[ -z "$v" ]]; then
        for g in gimp gimp-3.2 gimp-3.0 /Applications/GIMP.app/Contents/MacOS/gimp; do
            if command -v "$g" >/dev/null 2>&1 || [[ -x "$g" ]]; then
                v="$("$g" --version 2>/dev/null | grep -oE '[0-9]+\.[0-9]+' | head -1)" && break
            fi
        done
    fi
    [[ "$v" =~ ^3\.[0-9]+ ]] && echo "${BASH_REMATCH[0]}"
}

profiles=()
for root in "${roots[@]}"; do
    [[ -d "$root" ]] || continue
    for d in "$root"/3.*/; do
        [[ -d "$d" ]] && profiles+=("${d%/}")
    done
done

if [[ "$MODE" == "uninstall" ]]; then
    removed=0
    for p in "${profiles[@]}"; do
        if [[ -d "$p/plug-ins/$NAME" ]]; then
            rm -rf "$p/plug-ins/$NAME"
            echo "Removed from $p"
            removed=1
        fi
    done
    [[ $removed == 1 ]] || echo "Nothing to remove — the plug-in isn't installed."
    exit 0
fi

if [[ ${#profiles[@]} -eq 0 ]]; then
    ver="$(detect_version || true)"

    # No GIMP at all, but Flatpak is here (SteamOS, Fedora, Mint, ...):
    # offer to install GIMP from Flathub for this user — no sudo needed.
    if [[ -z "$ver" ]] && command -v flatpak >/dev/null 2>&1; then
        answer="n"
        if [[ "${INSTALL_GIMP:-}" == "1" ]]; then
            answer="y"
        elif [[ -t 0 ]]; then
            read -r -p "GIMP 3 isn't installed. Install it now from Flathub (about 400 MB)? [Y/n] " answer
            answer="${answer:-y}"
        fi
        if [[ "$answer" =~ ^[Yy] ]]; then
            flatpak remote-add --user --if-not-exists flathub \
                https://dl.flathub.org/repo/flathub.flatpakrepo
            flatpak install --user -y --noninteractive flathub org.gimp.GIMP
            ver="$(detect_version || true)"
        fi
    fi

    if [[ -z "$ver" ]]; then
        echo "No GIMP 3 found. Install GIMP 3 (https://www.gimp.org/downloads/)," >&2
        echo "start it once, then run this installer again." >&2
        command -v flatpak >/dev/null 2>&1 && \
            echo "Or let this installer fetch it from Flathub: INSTALL_GIMP=1 ./install.sh" >&2
        exit 1
    fi
    # GIMP hasn't been started yet, so it has no profile. Recent Flatpak
    # builds use ~/.config/GIMP, older ones ~/.var/app/...: cover both.
    profiles+=("${roots[0]}/$ver")
    if command -v flatpak >/dev/null 2>&1 && \
            flatpak info org.gimp.GIMP >/dev/null 2>&1 && [[ ${#roots[@]} -gt 1 ]]; then
        profiles+=("${roots[1]}/$ver")
    fi
    echo "GIMP $ver hasn't created its profile yet; creating it."
fi

for p in "${profiles[@]}"; do
    dest="$p/plug-ins/$NAME"
    mkdir -p "$dest"
    cp "$SRC/$NAME.py" "$dest/$NAME.py"
    chmod 755 "$dest/$NAME.py"
    echo "Installed into $dest"
done

cat <<EOF

Done. Restart GIMP, open an image and choose:
    File ▸ Print as A4 Poster…
EOF
