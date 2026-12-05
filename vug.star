load("vug/dotfiles.star", "DOTFILES")
load("vug/packages.star", "PACKAGES")

_HOME_FILES = {
    ".config/dev-ca/rootCA.pem": {
        "owner": "vug",
        "source": "secrets/dev-rootCA.pem",
    },
    ".config/zellij/config.kdl": {
        "owner": "vug",
        "source": "home-manager/features/zellij/config.kdl",
    },
    ".config/zellij/layouts/sando.kdl": {
        "owner": "vug",
        "source": "home-manager/features/zellij/layouts/sando.kdl",
    },
    ".config/tigervnc/default.tigervnc": {
        "owner": "vug",
        "text": '''TigerVNC Configuration file Version 1.0
AutoSelect=0
PreferredEncoding=Tight
QualityLevel=6
CompressLevel=2
Shared=1
''',
    },
    ".config/worktrunk/config.toml": {
        "owner": "vug",
        "text": '''[post-start]
copy-agent-config = """
set -e
MAIN={{ primary_worktree_path }}
cd {{ worktree_path }}

# .claude/ 配下の追跡ファイル
if [ -d "$MAIN/.claude" ]; then
  git ls-files .claude/ | while IFS= read -r f; do
    [ -e "$MAIN/$f" ] && [ -e "$f" ] && \\
      cp "$MAIN/$f" "$f" && \\
      git update-index --skip-worktree "$f"
  done
fi

# 単独ファイル
for f in .mcp.json AGENTS.md CLAUDE.md; do
  [ -e "$MAIN/$f" ] && [ -e "$f" ] && \\
    cp "$MAIN/$f" "$f" && \\
    git update-index --skip-worktree "$f"
done
"""
''',
    },
    ".config/xfce4/helpers.rc": {
        "owner": "vug",
        "text": '''WebBrowser=firefox
TerminalEmulator=wezterm
''',
    },
    # Keep the MIME registration, file arguments, and actions of qpdfview's launcher.
    ".local/share/applications/qpdfview.desktop": {
        "owner": "vug",
        "text": '''[Desktop Entry]
Type=Application
Name=qpdfview
Icon=qpdfview
Categories=Viewer;Office;
Terminal=false
TryExec=qpdfview
Exec=qpdfview --unique %F
MimeType=application/pdf;application/x-pdf;text/pdf;text/x-pdf;image/pdf;image/x-pdf;application/postscript;image/vnd.djvu;image/x-djvu;
Actions=ChooseInstance;NonUniqueInstance;

[Desktop Action ChooseInstance]
Name=Choose instance
Exec=qpdfview --unique --choose-instance %F

[Desktop Action NonUniqueInstance]
Name=Non-unique instance
Exec=qpdfview %F
''',
    },
    ".config/mimeapps.list": {
        "owner": "vug",
        "format": "ini",
        "data": {
            "Added Associations": {},
            "Default Applications": {
                "text/html": "firefox.desktop",
                "x-scheme-handler/cherrystudio": "cherry-studio.desktop",
                "x-scheme-handler/http": "firefox.desktop",
                "x-scheme-handler/https": "firefox.desktop",
            },
            "Removed Associations": {},
        },
    },
}

def configure(ctx):
    dotfiles = dict(DOTFILES)
    dotfiles.update(_HOME_FILES)
    packages = dict(PACKAGES)
    packages["brave"] = {
        "attr": ["brave"],
        "outputs": ["out"],
        "overlay": "vug-packages",
        "record": "brave",
        "version": "1.100.62",
    }
    return {
        "schema_version": 1,
        "profile": {
            "id": "home",
            "kind": "home",
            "host": ctx.host,
            "user": ctx.user,
            "system": ctx.system,
            "store_backend": "nix-daemon",
        },
        "nixpkgs": {
            # The Brave registry version requires this revision.
            "rev": "643809054d65fdd466a63e3155b8c498cb483c04",
            "allow_unfree": True,
            "permitted_insecure": [],
        },
        "overlays": [{
            "id": "vug-packages",
            "visibility": "public",
            "registry_rev": "9bd1fa97e9447716f15b99ca771bed297dabd55b",
            "digest": "0b042e20ca737146e8d2cc0bcd60be9405bb83bb0293a035059cd81504fe8097",
        }],
        "packages": packages,
        "dotfiles": dotfiles,
        "desktop_entries": {
            "Alacritty": {
                "owner": "vug",
                "name": "Alacritty",
                "package": "alacritty",
                "executable": "bin/alacritty",
                "icon": "Alacritty",
                "categories": ["System", "TerminalEmulator"],
            },
            "brave-browser": {
                "owner": "vug",
                "name": "Brave Web Browser",
                "package": "brave",
                "executable": "bin/brave",
                "icon": "brave-browser",
                "categories": ["Network", "WebBrowser"],
            },
            "org.pulseaudio.pavucontrol": {
                "owner": "vug",
                "name": "Volume Control",
                "package": "pavucontrol",
                "executable": "bin/pavucontrol",
                "icon": "org.pulseaudio.pavucontrol",
                "categories": ["AudioVideo", "Audio", "Mixer", "GTK", "Settings", "X-XFCE-SettingsDialog", "X-XFCE-HardwareSettings"],
            },
        },
    }
