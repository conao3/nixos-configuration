{
  writeShellApplication,
  ffmpeg-full,
  libnotify,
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
    python3
    slop
    xclip
    xrandr
  ];
  text = ''
    exec python3 ${./rec-screen.py} "$@"
  '';
}
