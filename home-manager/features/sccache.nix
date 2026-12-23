{ pkgs, ... }:
{
  home.packages = [ pkgs.sccache ];

  home.file.".cargo/config.toml".text = ''
    [build]
    rustc-wrapper = "${pkgs.sccache}/bin/sccache"
  '';
}
