"Static files and Fcitx configuration shared with Home Manager."

_CONFIG_SOURCE = "home-manager/features/dotfiles/"

_CONFIG_FILES = [
    ".config/cljgen/templates/file/readme/.cljgen.yml",
    ".config/cljgen/templates/file/readme/README.md",
    ".config/cljgen/templates/generic/init.el-minimum/.cljgen.yml",
    ".config/cljgen/templates/generic/init.el-minimum/{{repo-name}}/init.el",
    ".config/cljgen/templates/license/apache-2.0/.cljgen.yml",
    ".config/cljgen/templates/license/apache-2.0/LICENSE",
    ".config/cljgen/templates/project/clojure/.cljgen.yml",
    ".config/cljgen/templates/project/clojure/.dir-locals.el",
    ".config/cljgen/templates/project/clojure/.gitignore",
    ".config/cljgen/templates/project/clojure/LICENSE",
    ".config/cljgen/templates/project/clojure/Makefile",
    ".config/cljgen/templates/project/clojure/README.md",
    ".config/cljgen/templates/project/clojure/deps.edn",
    ".config/cljgen/templates/project/clojure/dev/user.clj",
    ".config/cljgen/templates/project/clojure/flake.nix",
    ".config/cljgen/templates/project/clojure/src/{{repo-name}}/core.clj",
    ".config/cljgen/templates/project/clojure/test/{{repo-name}}/core_test.clj",
    ".config/cljgen/templates/project/clojure/tests.edn",
    ".config/cljgen/templates/project/elisp/.cljgen.yml",
    ".config/cljgen/templates/project/elisp/.dir-locals.el",
    ".config/cljgen/templates/project/elisp/.github/workflows/test.yml",
    ".config/cljgen/templates/project/elisp/.gitignore",
    ".config/cljgen/templates/project/elisp/Keg",
    ".config/cljgen/templates/project/elisp/LICENSE",
    ".config/cljgen/templates/project/elisp/Makefile",
    ".config/cljgen/templates/project/elisp/README.org",
    ".config/cljgen/templates/project/elisp/{{repo-name}}-tests.el",
    ".config/cljgen/templates/project/elisp/{{repo-name}}.el",
    ".config/clojure/.gitignore",
    ".config/clojure/deps.edn",
]

DOTFILES = {
    name: {"owner": "vug", "source": _CONFIG_SOURCE + name}
    for name in _CONFIG_FILES
}

DOTFILES.update({
    ".config/fcitx5/conf/skk.conf": {
        "owner": "vug",
        "source": "home-manager/features/dotfiles/fcitx5/skk.conf",
    },
    ".config/nrepl/nrepl.edn": {
        "owner": "vug",
        "source": "home-manager/features/dotfiles/nrepl.edn",
    },
    ".config/fcitx5/config": {
        "owner": "vug",
        "text": (
            "[Hotkey]\nEnumerateWithTriggerKeys=True\nAltTriggerKeys=\n"
            + '''EnumerateForwardKeys=
EnumerateBackwardKeys=
EnumerateSkipFirst=False
TogglePreedit=
ModifierOnlyKeyTimeout=250

[Hotkey/TriggerKeys]
0=Alt+space

[Hotkey/EnumerateGroupForwardKeys]
0=Super+space

[Hotkey/EnumerateGroupBackwardKeys]
0=Shift+Super+space

[Hotkey/ActivateKeys]
0=Hangul_Hanja

[Hotkey/DeactivateKeys]
0=Hangul_Romaja

[Hotkey/PrevPage]
0=Up

[Hotkey/NextPage]
0=Down

[Hotkey/PrevCandidate]
0=Shift+Tab

[Hotkey/NextCandidate]
0=Tab

[Behavior]
ActiveByDefault=False
resetStateWhenFocusIn=Program
ShareInputState=No
PreeditEnabledByDefault=True
ShowInputMethodInformation=True
showInputMethodInformationWhenFocusIn=False
CompactInputMethodInformation=True
ShowFirstInputMethodInformation=True
DefaultPageSize=5
OverrideXkbOption=False
CustomXkbOption=
EnabledAddons=
DisabledAddons=
PreloadInputMethod=True
AllowInputMethodForPassword=False
ShowPreeditForPassword=False
AutoSavePeriod=30
'''
        ),
    },
})
