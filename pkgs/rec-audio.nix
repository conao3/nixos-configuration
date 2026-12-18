{
  lib,
  writeShellApplication,
  excludedSinkNames ? [ ],
  ffmpeg,
  pulseaudio,
}:
writeShellApplication {
  name = "rec-audio";
  runtimeInputs = [
    ffmpeg
    pulseaudio
  ];
  text = ''
    usage() {
      cat <<'EOF'
    usage: rec-audio [-o DIR] [-s SYSTEM_SOURCE] [-m MIC_SOURCE] [-l]

    開始時に存在する各出力の monitor とマイクを別々に録音する。Ctrl-C で停止後、ミックスを作成する。
    自動選択の除外リスト (出力名の部分一致、大文字小文字を区別しない): ${if excludedSinkNames == [ ] then "なし" else lib.concatStringsSep ", " excludedSinkNames}
    -s の明示指定は除外リストより優先。録音中に新しく追加された出力は対象外。
    DIR/YYYYMMDD-HHMMSS.mka  出力ごとに 1 トラック、最後が mic (FLAC)
    DIR/YYYYMMDD-HHMMSS.opus 全トラックのミックス

      -o DIR     出力先 (既定 ~/Recordings)
      -s SOURCE  システム音声のソース名 (既定は各出力の monitor)
      -m SOURCE  マイクのソース名 (既定 @DEFAULT_SOURCE@)
      -l         ソース名の一覧を表示して終了
    EOF
    }

    out_dir="$HOME/Recordings"
    system_src=""
    mic_src="@DEFAULT_SOURCE@"

    while getopts "o:s:m:lh" opt; do
      case "$opt" in
        o) out_dir="$OPTARG" ;;
        s) system_src="$OPTARG" ;;
        m) mic_src="$OPTARG" ;;
        l) pactl list short sources; exit 0 ;;
        *) usage; exit 2 ;;
      esac
    done

    mkdir -p "$out_dir"
    base="$out_dir/$(date +%Y%m%d-%H%M%S)"

    if [[ -n "$system_src" ]]; then
      sources=("$system_src")
    else
      sinks="$(pactl list short sinks)"
      excluded=(${lib.escapeShellArgs excludedSinkNames})
      sources=()
      while read -r _ sink _; do
        [[ -n "$sink" ]] || continue
        for name in "''${excluded[@]}"; do
          if [[ -n "$name" && "''${sink,,}" == *"''${name,,}"* ]]; then
            continue 2
          fi
        done
        sources+=("$sink.monitor")
      done <<< "$sinks"
      if (( ''${#sources[@]} == 0 )); then
        echo "rec-audio: 録音できる出力がありません" >&2
        exit 1
      fi
    fi

    mic_index=''${#sources[@]}
    sources+=("$mic_src")
    inputs=()
    tracks=()
    for i in "''${!sources[@]}"; do
      src="''${sources[i]}"
      title="system: ''${src%.monitor}"
      if (( i == mic_index )); then
        title=mic
      fi
      echo "track $((i + 1)): $title"
      # Pulse inputs open sequentially. Keep their start offsets relative to input 0.
      inputs+=(-thread_queue_size 1024 -isync 0 -f pulse -i "$src")
      tracks+=(-map "$i:a" "-metadata:s:a:$i" "title=$title")
    done
    echo "output: $base.mka (Ctrl-C で停止)"

    # The terminal sends SIGINT to both Bash and FFmpeg. Let FFmpeg finalize the MKA.
    status=0
    trap ':' INT
    ffmpeg -hide_banner -loglevel warning -stats -n "''${inputs[@]}" \
      "''${tracks[@]}" -af aresample=48000:async=1:first_pts=0 \
      -c:a flac "$base.mka" || status=$?
    trap - INT
    if (( status != 0 && status != 255 )); then
      exit "$status"
    fi

    echo "mix: $base.opus"
    ffmpeg -hide_banner -loglevel warning -stats -n -i "$base.mka" \
      -filter_complex "amix=inputs=''${#sources[@]}:duration=longest:normalize=0" \
      -c:a libopus -b:a 64k "$base.opus"
  '';
}
