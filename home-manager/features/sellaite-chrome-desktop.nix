{
  inputs,
  lib,
  pkgs,
  system,
  ...
}:
let
  sellaite = inputs.sellaite.packages.${system}.default;
  sellaiteChromeDesktop = pkgs.writeShellApplication {
    name = "sellaite-chrome-desktop";
    runtimeInputs = [
      sellaite
      pkgs.coreutils
      pkgs.jq
    ];
    text = ''
      dir="''${SELLAITE_CHROME_DIR:-$XDG_RUNTIME_DIR/sellaite-chrome}"
      link="$dir/wayland-0"
      width="''${SELLAITE_CHROME_WIDTH:-1920}"
      height="''${SELLAITE_CHROME_HEIGHT:-1080}"

      coproc SERVER { exec sellaite mcp serve-mcp; }
      mcp_pid=$SERVER_PID
      server_in=''${SERVER[1]}
      server_out=''${SERVER[0]}

      stopping=0
      trap 'stopping=1; exec {server_in}>&-' TERM INT
      trap 'rm -f "$link"' EXIT

      send() {
        printf '%s\n' "$1" >&"$server_in"
      }

      send '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"sellaite-chrome-desktop","version":"1"}}}'
      send '{"jsonrpc":"2.0","method":"notifications/initialized"}'
      send "$(jq -cn --argjson w "$width" --argjson h "$height" \
        '{jsonrpc:"2.0",id:2,method:"tools/call",params:{name:"start_desktop",arguments:{width:$w,height:$h,xwayland:false}}}')"

      response=""
      while IFS= read -r -t 120 -u "$server_out" line; do
        if [ "$(jq -r '.id // empty' <<<"$line")" = 2 ]; then
          response=$line
          break
        fi
      done
      if [ -z "$response" ]; then
        echo "sellaite-chrome-desktop: no start_desktop response from sellaite mcp serve-mcp" >&2
        exit 1
      fi
      if ! jq -e '(.error == null) and (.result.isError != true)' <<<"$response" >/dev/null; then
        echo "sellaite-chrome-desktop: start_desktop failed: $response" >&2
        exit 1
      fi
      info=$(jq -c '.result.content[0].text | fromjson' <<<"$response")
      runtime_dir=$(jq -r '.XdgRuntimeDir' <<<"$info")
      socket="$runtime_dir/$(jq -r '.WaylandDisplay' <<<"$info")"
      echo "sellaite-chrome-desktop: desktop $(jq -r '.Id' <<<"$info") at $socket, linked from $link" >&2

      mkdir -p "$dir"
      ln -sfn "$socket" "$link.tmp"
      mv -fT "$link.tmp" "$link"

      rc=0
      wait "$mcp_pid" || rc=$?
      while [ "$stopping" = 1 ] && kill -0 "$mcp_pid" 2>/dev/null; do
        rc=0
        wait "$mcp_pid" || rc=$?
      done
      for _ in $(seq 100); do
        [ -e "$runtime_dir" ] || break
        sleep 0.1
      done
      if [ "$stopping" = 1 ]; then
        exit 0
      fi
      echo "sellaite-chrome-desktop: sellaite mcp serve-mcp exited with status $rc" >&2
      exit 1
    '';
  };
  configureChromeDevtoolsSellaite = pkgs.writeScript "configure-chrome-devtools-sellaite" ''
    #!${pkgs.python3}/bin/python3
    import os
    import re
    import tomllib
    from pathlib import Path


    def main() -> None:
        uid = os.getuid()
        socket_path = f"/run/user/{uid}/sellaite-chrome/wayland-0"
        cfg_dir = Path.home() / ".config" / "chrome-devtools"
        cfg_path = cfg_dir / "config.toml"
        cfg_dir.mkdir(parents=True, exist_ok=True)

        if not cfg_path.exists():
            content = f'[[profiles]]\nname = "conao3"\nwayland_display = "{socket_path}"\n'
        else:
            raw = cfg_path.read_text(encoding="utf-8")
            data = tomllib.loads(raw)
            profiles = data.get("profiles", [])
            if any(p.get("name") == "conao3" and p.get("wayland_display") == socket_path for p in profiles):
                return

            lines = raw.splitlines(keepends=True)
            out = []
            in_profile = False
            is_target = False
            found_target = False
            wrote_key = False
            header_re = re.compile(r"^\s*\[")
            profile_re = re.compile(r"^\s*\[\[profiles\]\]\s*(?:#.*)?$")
            name_re = re.compile(r'^\s*name\s*=\s*"conao3"\s*(?:#.*)?$')
            wd_re = re.compile(r"^\s*wayland_display\s*=")

            def flush_missing_key() -> None:
                nonlocal wrote_key
                if is_target and not wrote_key:
                    trailing_blank = []
                    while out and out[-1].strip() == "":
                        trailing_blank.append(out.pop())
                    if out and not out[-1].endswith("\n"):
                        out[-1] += "\n"
                    out.append(f'wayland_display = "{socket_path}"\n')
                    out.extend(reversed(trailing_blank))
                    wrote_key = True

            for line in lines:
                if profile_re.match(line):
                    flush_missing_key()
                    in_profile = True
                    is_target = False
                    wrote_key = False
                    out.append(line)
                    continue
                if header_re.match(line):
                    flush_missing_key()
                    in_profile = False
                    is_target = False
                    out.append(line)
                    continue
                if in_profile and name_re.match(line):
                    is_target = True
                    found_target = True
                    out.append(line)
                    continue
                if is_target and wd_re.match(line):
                    out.append(f'wayland_display = "{socket_path}"\n')
                    wrote_key = True
                    continue
                out.append(line)

            flush_missing_key()
            if not found_target:
                if out and not out[-1].endswith("\n"):
                    out[-1] += "\n"
                if out and out[-1].strip():
                    out.append("\n")
                out.append(f'[[profiles]]\nname = "conao3"\nwayland_display = "{socket_path}"\n')

            content = "".join(out)

        parsed = tomllib.loads(content)
        assert any(
            p.get("name") == "conao3" and p.get("wayland_display") == socket_path
            for p in parsed.get("profiles", [])
        )

        tmp_path = cfg_path.with_suffix(".toml.tmp")
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, cfg_path)


    if __name__ == "__main__":
        main()
  '';
in
{
  home.activation.configureChromeDevtoolsSellaite = lib.mkIf pkgs.stdenv.hostPlatform.isLinux (
    lib.hm.dag.entryAfter [ "writeBoundary" ] ''
      run ${configureChromeDevtoolsSellaite}
    ''
  );

  systemd.user.services.sellaite-chrome-desktop = lib.mkIf pkgs.stdenv.hostPlatform.isLinux {
    Unit = {
      Description = "sellaite desktop for chrome-devtools (Wayland socket at %t/sellaite-chrome/wayland-0)";
      X-SwitchMethod = "keep-old";
    };
    Service = {
      ExecStart = lib.getExe sellaiteChromeDesktop;
      KillMode = "mixed";
      Restart = "always";
      RestartSec = 5;
    };
    Install.WantedBy = [ "default.target" ];
  };
}
