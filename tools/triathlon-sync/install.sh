#!/usr/bin/env bash
set -euo pipefail
umask 077

source_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
install_dir="$HOME/.local/share/bs5c-triathlon"
config_dir="$HOME/.config/bs5c-triathlon"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"

install -d -m 700 "$install_dir" "$config_dir" "$unit_dir"
if [[ ! -x "$install_dir/venv/bin/python" ]]; then
    if command -v python3 >/dev/null &&
        python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))'; then
        python3 -m venv "$install_dir/venv"
    elif command -v python3.12 >/dev/null; then
        python3.12 -m venv "$install_dir/venv"
    elif command -v uv >/dev/null; then
        uv venv --seed --python 3.12 "$install_dir/venv"
    else
        printf '%s\n' 'Install Python 3.12 or later with venv support, or put uv on PATH.' >&2
        exit 1
    fi
fi
"$install_dir/venv/bin/python" -m pip install -r "$source_dir/requirements.txt"
install -m 600 "$source_dir"/{sync.py,plan.py,destinations.py,race_estimates.py,race_fatigue.py,strength_preview.py,training_level.py,training_speed.py,training_status.py,training_weather.py,config.example.json} "$install_dir/"
if [[ ! -e "$config_dir/config.json" ]]; then
    install -m 600 "$source_dir/config.example.json" "$config_dir/config.json"
fi
install -m 600 "$source_dir"/bs5c-triathlon.{service,timer} "$unit_dir/"
systemctl --user daemon-reload
printf '%s\n' "Installed at $install_dir" 'Authorise both accounts and run a preview before enabling the timer.'
