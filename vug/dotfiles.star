"Static files deployed by vug from vug/files/ (mirroring $HOME paths)."

_FILES_ROOT = "vug/files/"

_STATIC_FILES = [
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
    ".config/fcitx5/conf/skk.conf",
    ".config/fcitx5/config",
    ".config/nrepl/nrepl.edn",
    ".config/tigervnc/default.tigervnc",
    ".config/worktrunk/config.toml",
    ".config/xfce4/helpers.rc",
    ".config/zellij/config.kdl",
    ".config/zellij/layouts/sando.kdl",
    ".local/share/applications/qpdfview.desktop",
]

DOTFILES = {
    name: {"owner": "vug", "source": _FILES_ROOT + name}
    for name in _STATIC_FILES
}
