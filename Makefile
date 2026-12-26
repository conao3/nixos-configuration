SHELL := bash
.SHELLFLAGS := -o pipefail -c

all:

NOM := nix run nixpkgs\#nix-output-monitor --

PYTHON ?= python3
NIX ?= nix

.PHONY: test
test:
	@set -e; export PYTHONDONTWRITEBYTECODE=1; \
	for suite in pkgs/tests/*.py; do \
		[ "$$suite" != pkgs/tests/ghq-sync.py ] || continue; \
		printf '\n==> %s\n' "$$suite"; \
		$(PYTHON) "$$suite"; \
	done

NODE ?= node

.PHONY: test-usage
test-usage:
	cd hosts/helios/usage && PYTHONDONTWRITEBYTECODE=1 $(PYTHON) -m unittest test_meters
	cd hosts/helios/usage && $(NODE) --test test-charts.mjs

LINT_TARGETS := \
	.\#nixosConfigurations.conao-nixos-example.config.system.build.toplevel.drvPath \
	.\#nixosConfigurations.conao-nixos-minimal.config.system.build.toplevel.drvPath

.PHONY: lint
lint:
	@status=0; \
	for target in $(LINT_TARGETS); do \
		printf 'Checking %s\n' "$$target"; \
		if ! diagnostics=$$($(NIX) eval --no-write-lock-file --raw "$$target" 2>&1 >/dev/null); then \
			printf 'Evaluation failed: %s\n' "$$target" >&2; \
			status=1; \
		fi; \
		if [ -n "$$diagnostics" ]; then printf '%s\n' "$$diagnostics" >&2; fi; \
		if printf '%s\n' "$$diagnostics" | grep -q 'evaluation warning:'; then status=1; fi; \
	done; \
	exit "$$status"

.PHONY: check-pinned update-pinned
check-pinned:
	$(PYTHON) pkgs/update-pinned.py --check

update-pinned:
	$(PYTHON) pkgs/update-pinned.py --update

.PHONY: update
update:
	nix flake update --log-format internal-json -v 2>&1 | $(NOM) --json
	$(MAKE) check-pinned
	$(MAKE) check-t3code

.PHONY: check-t3code
check-t3code:
	nix build --impure --no-link --expr 'let f = builtins.getFlake ("git+file://" + toString ./.); system = "x86_64-linux"; in (import ./pkgs/t3code.nix { inputs = f.inputs; inherit system; pkgs = f.inputs.nixpkgs.legacyPackages.$${system}; }).t3code-desktop' --log-format internal-json -v 2>&1 | $(NOM) --json

.PHONY: vm-minimal
vm-minimal:
	nix build -L .#nixosConfigurations.conao-nixos-minimal.config.system.build.vm --out-link result-minimal --log-format internal-json -v 2>&1 | $(NOM) --json
	./result-minimal/bin/run-conao-nixos-minimal-vm
