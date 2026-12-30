{
  pkgs,
  lib,
  config,
  ...
}:
let
  xfconfSettings = {
    xfce4-keyboard-shortcuts = {
      "/commands/custom/<Alt>F1" = null;
      "/commands/custom/<Alt>F2" = null;
      "/commands/custom/<Alt>F2/startup-notify" = null;
      "/commands/custom/<Alt>F3" = null;
      "/commands/custom/<Alt>F3/startup-notify" = null;
      "/commands/custom/<Alt>Print" = null;
      "/commands/custom/<Alt><Super>s" = null;
      "/commands/custom/HomePage" = null;
      "/commands/custom/override" = null;
      "/commands/custom/<Primary><Alt>Delete" = null;
      "/commands/custom/<Primary><Alt>Escape" = null;
      "/commands/custom/<Primary><Alt>f" = null;
      "/commands/custom/<Primary><Alt>l" = null;
      "/commands/custom/<Primary><Alt>t" = null;
      "/commands/custom/<Primary>Escape" = null;
      "/commands/custom/<Primary><Shift>Escape" = null;
      "/commands/custom/Print" = null;
      "/commands/custom/<Shift>Print" = null;
      "/commands/custom/<Super>" = null;
      "/commands/custom/<Super>p" = null;
      "/commands/custom/<Super>r" = null;
      "/commands/custom/<Super>r/startup-notify" = null;
      "/commands/custom/XF86Display" = null;
      "/commands/custom/XF86Mail" = null;
      "/commands/custom/XF86WWW" = null;
      "/commands/default/<Alt>F1" = null;
      "/commands/default/<Alt>F2" = null;
      "/commands/default/<Alt>F2/startup-notify" = null;
      "/commands/default/<Alt>F3" = null;
      "/commands/default/<Alt>F3/startup-notify" = null;
      "/commands/default/<Alt>Print" = null;
      "/commands/default/<Alt><Super>s" = null;
      "/commands/default/HomePage" = null;
      "/commands/default/<Primary><Alt>Delete" = null;
      "/commands/default/<Primary><Alt>Escape" = null;
      "/commands/default/<Primary><Alt>f" = null;
      "/commands/default/<Primary><Alt>l" = null;
      "/commands/default/<Primary><Alt>t" = null;
      "/commands/default/<Primary>Escape" = null;
      "/commands/default/<Primary><Shift>Escape" = null;
      "/commands/default/Print" = null;
      "/commands/default/<Shift>Print" = null;
      "/commands/default/<Super>e" = null;
      "/commands/default/<Super>p" = null;
      "/commands/default/<Super>r" = null;
      "/commands/default/<Super>r/startup-notify" = null;
      "/commands/default/XF86Display" = null;
      "/commands/default/XF86Mail" = null;
      "/commands/default/XF86WWW" = null;
      "/providers" = null;
      "/xfwm4/default/<Alt>Delete" = null;
      "/xfwm4/default/<Alt>F10" = null;
      "/xfwm4/default/<Alt>F11" = null;
      "/xfwm4/default/<Alt>F12" = null;
      "/xfwm4/default/<Alt>F4" = null;
      "/xfwm4/default/<Alt>F6" = null;
      "/xfwm4/default/<Alt>F7" = null;
      "/xfwm4/default/<Alt>F8" = null;
      "/xfwm4/default/<Alt>F9" = null;
      "/xfwm4/default/<Alt>Insert" = null;
      "/xfwm4/default/<Alt><Shift>Tab" = null;
      "/xfwm4/default/<Alt>space" = null;
      "/xfwm4/default/<Alt>Tab" = null;
      "/xfwm4/default/Down" = null;
      "/xfwm4/default/Escape" = null;
      "/xfwm4/default/Left" = null;
      "/xfwm4/default/<Primary><Alt>d" = null;
      "/xfwm4/default/<Primary><Alt>Down" = null;
      "/xfwm4/default/<Primary><Alt>End" = null;
      "/xfwm4/default/<Primary><Alt>Home" = null;
      "/xfwm4/default/<Primary><Alt>KP_1" = null;
      "/xfwm4/default/<Primary><Alt>KP_2" = null;
      "/xfwm4/default/<Primary><Alt>KP_3" = null;
      "/xfwm4/default/<Primary><Alt>KP_4" = null;
      "/xfwm4/default/<Primary><Alt>KP_5" = null;
      "/xfwm4/default/<Primary><Alt>KP_6" = null;
      "/xfwm4/default/<Primary><Alt>KP_7" = null;
      "/xfwm4/default/<Primary><Alt>KP_8" = null;
      "/xfwm4/default/<Primary><Alt>KP_9" = null;
      "/xfwm4/default/<Primary><Alt>Left" = null;
      "/xfwm4/default/<Primary><Alt>Right" = null;
      "/xfwm4/default/<Primary><Alt>Up" = null;
      "/xfwm4/default/<Primary>F1" = null;
      "/xfwm4/default/<Primary>F10" = null;
      "/xfwm4/default/<Primary>F11" = null;
      "/xfwm4/default/<Primary>F12" = null;
      "/xfwm4/default/<Primary>F2" = null;
      "/xfwm4/default/<Primary>F3" = null;
      "/xfwm4/default/<Primary>F4" = null;
      "/xfwm4/default/<Primary>F5" = null;
      "/xfwm4/default/<Primary>F6" = null;
      "/xfwm4/default/<Primary>F7" = null;
      "/xfwm4/default/<Primary>F8" = null;
      "/xfwm4/default/<Primary>F9" = null;
      "/xfwm4/default/<Primary><Shift><Alt>Left" = null;
      "/xfwm4/default/<Primary><Shift><Alt>Right" = null;
      "/xfwm4/default/<Primary><Shift><Alt>Up" = null;
      "/xfwm4/default/Right" = null;
      "/xfwm4/default/<Shift><Alt>Page_Down" = null;
      "/xfwm4/default/<Shift><Alt>Page_Up" = null;
      "/xfwm4/default/<Super>KP_Down" = null;
      "/xfwm4/default/<Super>KP_End" = null;
      "/xfwm4/default/<Super>KP_Home" = null;
      "/xfwm4/default/<Super>KP_Left" = null;
      "/xfwm4/default/<Super>KP_Next" = null;
      "/xfwm4/default/<Super>KP_Page_Up" = null;
      "/xfwm4/default/<Super>KP_Right" = null;
      "/xfwm4/default/<Super>KP_Up" = null;
      "/xfwm4/default/<Super>Tab" = null;
      "/xfwm4/default/Up" = null;
    };

    xfce4-power-manager = {
      "/xfce4-power-manager/dpms-enabled" = false;
      "/xfce4-power-manager/blank-on-ac" = 0;
      "/xfce4-power-manager/dpms-on-ac-off" = 0;
      "/xfce4-power-manager/dpms-on-ac-sleep" = 0;
      "/xfce4-power-manager/inactivity-on-ac" = 14;
      "/xfce4-power-manager/inactivity-sleep-mode-on-ac" = 1;
      "/xfce4-power-manager/blank-on-battery" = 0;
      "/xfce4-power-manager/dpms-on-battery-off" = 0;
      "/xfce4-power-manager/dpms-on-battery-sleep" = 0;
      "/xfce4-power-manager/inactivity-on-battery" = 14;
      "/xfce4-power-manager/inactivity-sleep-mode-on-battery" = 1;
    };

    keyboards = {
      "/Default/KeyRepeat/Delay" = 200;
      "/Default/KeyRepeat/Rate" = 50;
    };

    xfwm4 = {
      "/general/raise_with_any_button" = false;
    };
  };

  xfconfNormalizedSettings = lib.mapAttrs (
    _: properties:
    lib.mapAttrs' (property: value: {
      name = lib.removePrefix "/" property;
      inherit value;
    }) properties
  ) xfconfSettings;

  xfconfNullProperties = builtins.concatLists (
    lib.mapAttrsToList (
      channel: properties:
      map (property: { inherit channel property; }) (
        lib.attrNames (lib.filterAttrs (_: value: value == null) properties)
      )
    ) xfconfNormalizedSettings
  );

  xfconfNonNullSettings = lib.mapAttrs (
    _: properties: lib.filterAttrs (_: value: value != null) properties
  ) xfconfNormalizedSettings;
in
{
  xdg.configFile."autostart/xfce4-notifyd.desktop".text = ''
    [Desktop Entry]
    Type=Application
    Name=xfce4-notifyd
    Hidden=true
  '';

  xdg.configFile."autostart/org.fcitx.Fcitx5.desktop".text = ''
    [Desktop Entry]
    Type=Application
    Name=Fcitx 5
    Exec=/run/current-system/sw/bin/fcitx5 -r -d
    NoDisplay=true
    Terminal=false
    StartupNotify=false
    X-GNOME-AutoRestart=false
    X-GNOME-Autostart-Notify=false
  '';

  services.dunst = {
    enable = !pkgs.stdenv.hostPlatform.isDarwin;
    settings = {
      global = {
        # Use a fixed monitor for stable placement.
        monitor = 0;
        follow = "none";
        width = 360;
        offset = "24x24";
        origin = "top-right";
        corner_radius = 8;
      };
      urgency_low = {
        timeout = 4;
      };
      urgency_normal = {
        timeout = 6;
      };
      urgency_critical = {
        timeout = 8;
      };
    };
  };

  xdg.dataFile."xfce4/helpers/wezterm.desktop".text = ''
    [Desktop Entry]
    Version=1.0
    Type=X-XFCE-Helper
    X-XFCE-Category=TerminalEmulator
    X-XFCE-CommandsWithParameter=wezterm start -- %s
    X-XFCE-Commands=wezterm
    Name=WezTerm
    Icon=org.wezfurlong.wezterm
  '';

  xsession = {
    enable = !pkgs.stdenv.hostPlatform.isDarwin;
    initExtra = "xset r rate 200 50 && xset s off -dpms";
  };

  xfconf = {
    enable = !pkgs.stdenv.hostPlatform.isDarwin;
    settings = xfconfNonNullSettings;
  };

  home.activation.xfconfRemovals = lib.hm.dag.entryAfter [ "xfconfSettings" ] (
    let
      load = pkgs.writeShellScript "xfconf-removals" ''
        ${config.lib.bash.initHomeManagerLib}
        ${lib.concatMapStringsSep "\n" (entry: ''
          ${pkgs.xfconf}/bin/xfconf-query \
            -c ${lib.escapeShellArg entry.channel} \
            -p ${lib.escapeShellArg "/${entry.property}"} \
            -r || true
        '') xfconfNullProperties}
      '';
    in
    ''
      if [[ -v DBUS_SESSION_BUS_ADDRESS ]]; then
        export DBUS_RUN_SESSION_CMD=""
      else
        export DBUS_RUN_SESSION_CMD="${pkgs.dbus}/bin/dbus-run-session --dbus-daemon=${pkgs.dbus}/bin/dbus-daemon"
      fi

      run $DBUS_RUN_SESSION_CMD ${load}

      unset DBUS_RUN_SESSION_CMD
    ''
  );
}
