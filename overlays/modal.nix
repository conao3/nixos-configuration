final: prev: {
  pythonPackagesExtensions = prev.pythonPackagesExtensions ++ [
    (pyfinal: pyprev: {
      synchronicity = pyprev.synchronicity.overridePythonAttrs (old: rec {
        version = "0.12.7";
        src = prev.fetchFromGitHub {
          owner = "modal-labs";
          repo = "synchronicity";
          tag = "v${version}";
          hash = "sha256-IOH69JpWIpKH/pzFoYA28XpKxPITHeHVtNhdwp6gfv0=";
        };
      });
      modal = pyprev.modal.overridePythonAttrs (old: rec {
        version = "1.7.1";
        src = prev.fetchFromGitHub {
          owner = "modal-labs";
          repo = "modal-client";
          tag = "py/v${version}";
          hash = "sha256-M1UKp11S9oazCaMOzgFrdP17gze2k2ZwGGOs/bmMMik=";
        };
        sourceRoot = "${src.name}/py";
        doCheck = false;
        postPatch = ''
          substituteInPlace pyproject.toml --replace-fail 'setuptools>=84.1,<85' 'setuptools'
          for f in $(grep -rl --include='*.py' 'def list(' modal); do
            sed -i 's/\([:>|] \)list\[/\1builtins.list[/g' "$f"
            if grep -q 'builtins\.list\[' "$f" && ! grep -q '^import builtins$' "$f"; then
              sed -i '0,/^import /{s/^import /import builtins\nimport /}' "$f"
            fi
          done
          patchShebangs protoc_plugin/plugin.py
          inv protoc
          inv type-stubs
        '';
      });
    })
  ];
}
