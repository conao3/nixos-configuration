{ pkgs }:
pkgs.writeShellScript "agent-op-guard-hook" ''
  exec ${pkgs.python3}/bin/python3 -I ${./op_guard.py} "$@"
''
