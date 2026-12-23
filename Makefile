SHELL := bash
.SHELLFLAGS := -o pipefail -c

all:

UNAME_S := $(shell uname -s)
NOM := nix run nixpkgs\#nix-output-monitor --

.PHONY: switch
switch:
ifeq ($(UNAME_S),Darwin)
	sudo -H nix run nix-darwin -- switch --flake . --show-trace |& $(NOM)
else
	@if [ -z "$$TMUX" ]; then echo 'error: run "make switch" inside tmux (for example, session nixos-configuration-user)' >&2; exit 1; fi
	nix flake archive >/dev/null
	nix build --no-link ".#nixosConfigurations.$$(hostname -s).config.system.build.toplevel" --log-format internal-json -v 2>&1 | $(NOM) --json
	os_candidate=$$(/run/current-system/sw/bin/nix build --no-link --print-out-paths ".#nixosConfigurations.$$(hostname -s).config.system.build.toplevel"); \
	python3 scripts/check-protected-units.py "$$os_candidate"
	sudo nixos-rebuild switch --flake . --log-format internal-json -v 2>&1 | $(NOM) --json
	systemctl --user daemon-reload || true
	systemctl --user restart timers.target || true
	# xfce4-appfinder は起動時の desktop エントリ (Exec の store path) を保持し続け、switch 後も古い版のアプリを起動する。止めて次回起動時に読み直させる
	-pkill -f '^xfce4-appfinder( |$$)'
	# sxhkd (voice-type の F9 などのホットキー) は設定ファイルを USR1 で再読み込みする。動いていなければ何もしない
	-pkill -USR1 -x sxhkd
	# T3 Code のパッチは稼働中のデスクトップアプリを開き直すまで効かない。古いビルドが動いていれば警告する
	-bash scripts/check-stale-t3code.sh
	@cat $(HOME)/.claude/settings-warnings.log 2>/dev/null || true
endif

.PHONY: switch-dry-run
switch-dry-run:
ifeq ($(UNAME_S),Darwin)
	sudo -H nix run nix-darwin -- switch --flake . --dry-run --show-trace |& $(NOM)
else
	sudo nixos-rebuild switch --flake . --dry-run --log-format internal-json -v 2>&1 | $(NOM) --json
endif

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

NIXOS_AGENT_DRV := .\#nixosConfigurations.conao-nixos-agent.config.system.build.toplevel.drvPath

.PHONY: lint lint-all
lint: lint_targets := $(NIXOS_AGENT_DRV)
lint-all: lint_targets := \
	.\#nixosConfigurations.conao-nixos-helios.config.system.build.toplevel.drvPath \
	.\#nixosConfigurations.conao-nixos-eos.config.system.build.toplevel.drvPath \
	$(NIXOS_AGENT_DRV) \
	.\#nixosConfigurations.conao-nixos-minimal.config.system.build.toplevel.drvPath \
	.\#darwinConfigurations.[REDACTED-HOST]
lint lint-all:
	@status=0; \
	for target in $(lint_targets); do \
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

MEMORY ?= 4096
CORES ?= 2
DISK_SIZE ?= 100G
VM_DISK ?= $(HOME)/vm/conao-nixos-agent.qcow2

.PHONY: edit-secrets
edit-secrets:
	[REDACTED-SECRET-TOOL] [REDACTED-SECRETS]/secrets.yaml

.PHONY: vm-agent
vm-agent:
	nix build -L .#nixosConfigurations.conao-nixos-agent.config.system.build.vm --log-format internal-json -v 2>&1 | $(NOM) --json
	@mkdir -p "$$(dirname "$(VM_DISK)")"
	@if [ -e "$(VM_DISK)" ]; then \
		QEMU_IMG=$$(nix build --no-link --print-out-paths nixpkgs#qemu-utils)/bin/qemu-img; \
		CUR=$$($$QEMU_IMG info --output=json "$(VM_DISK)" | nix run nixpkgs#jq -- -r '."virtual-size"'); \
		WANT=$$(numfmt --from=iec $(DISK_SIZE)); \
		if [ -n "$$CUR" ] && [ "$$CUR" -lt "$$WANT" ]; then $$QEMU_IMG resize "$(VM_DISK)" $(DISK_SIZE); fi; \
	fi
	rm -f /tmp/virtiofsd-dev-repos.sock
	nix run nixpkgs#virtiofsd -- --socket-path=/tmp/virtiofsd-dev-repos.sock --shared-dir=$(HOME)/ghq --sandbox none & \
	VIRTIOFSD_PID=$$!; \
	while [ ! -S /tmp/virtiofsd-dev-repos.sock ]; do sleep 0.1; done; \
	NIX_DISK_IMAGE="$(VM_DISK)" QEMU_OPTS="-m $(MEMORY) -smp $(CORES) -object memory-backend-memfd,id=mem,share=on,size=$(MEMORY)M -machine memory-backend=mem" ./result/bin/run-conao-nixos-agent-vm; \
	kill $$VIRTIOFSD_PID 2>/dev/null || true

.PHONY: vm-minimal
vm-minimal:
	nix build -L .#nixosConfigurations.conao-nixos-minimal.config.system.build.vm --out-link result-minimal --log-format internal-json -v 2>&1 | $(NOM) --json
	./result-minimal/bin/run-conao-nixos-minimal-vm

.PHONY: vm-agent-switch
vm-agent-switch:
	NIX_SSHOPTS="-p 2222" nixos-rebuild switch --flake .#conao-nixos-agent --target-host conao@localhost --sudo --log-format internal-json -v 2>&1 | $(NOM) --json

.PHONY: vm-agent-fix-openclaw
vm-agent-fix-openclaw:
	cat prompts/fix-openclaw.md | claude --dangerously-skip-permissions
