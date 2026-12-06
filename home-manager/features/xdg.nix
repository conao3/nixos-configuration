{
  xdg.configFile."xfce4/helpers.rc" = {
    force = true;
    source = ../../vug/files/.config/xfce4/helpers.rc;
  };

  xdg.mimeApps = {
    enable = true;
    defaultApplications = {
      "text/html" = "firefox.desktop";
      "x-scheme-handler/http" = "firefox.desktop";
      "x-scheme-handler/https" = "firefox.desktop";
    };
  };
}
