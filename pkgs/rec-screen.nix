{
  writeShellApplication,
  ffmpeg-full,
  libnotify,
  pulseaudio,
  python3,
  slop,
  xclip,
  xrandr,
}:
writeShellApplication {
  name = "rec-screen";
  runtimeInputs = [
    ffmpeg-full
    libnotify
    pulseaudio
    python3
    slop
    xclip
    xrandr
  ];
  text = ''
    exec python3 ${./rec-screen.py} "$@"
  '';
}
