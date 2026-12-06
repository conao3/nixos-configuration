{ ... }:
{
  home.file = {
    ".config/cljgen" = {
      source = ../../../vug/files/.config/cljgen;
      recursive = true;
    };
    ".config/clojure" = {
      source = ../../../vug/files/.config/clojure;
      recursive = true;
    };
    ".config/nrepl/nrepl.edn".source = ../../../vug/files/.config/nrepl/nrepl.edn;
    ".config/fcitx5/config".source = ../../../vug/files/.config/fcitx5/config;
    ".config/fcitx5/conf/skk.conf".source = ../../../vug/files/.config/fcitx5/conf/skk.conf;
  };
}
