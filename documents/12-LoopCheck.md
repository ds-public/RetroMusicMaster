# 12 利用先での確認手順

書き出した音声と MIDI を、実際の利用先で確かめる手順を示す。合格の基準は [品質と完成条件](10-Quality.md#ループの確認先) のとおり、途切れ、雑音、テンポの乱れがないこととする。

## 確認用ファイルの用意

```powershell
.\rmm.bat render Samples\field\field.rmm.json --output ai_temporary\field.ogg
.\rmm.bat render Samples\field\field.rmm.json --output ai_temporary\field.wav
.\rmm.bat export-midi Samples\field\field.rmm.json --output ai_temporary\field.mid
.\.venv\Scripts\python.exe ai_temporary\tools\build_loop_page.py Samples\field\field.rmm.json ai_temporary\loop.html
```

`render` の結果の `loop` に、開始位置（`start`）と長さ（`length`）がサンプル数で示される。「草原の道」は、44,100 Hz で開始 195,227、長さ 641,454 となる。継ぎ目は、再生を始めてから 18.97 秒の位置に来る。

## ブラウザ

1. `ai_temporary` の `loop.html` をブラウザで開く。
2. 「自動の確認」がすべて合格になることを確かめる。
3. 「継ぎ目の 4 秒前から」を押し、WAV と Ogg の継ぎ目を聴く。

Chrome または Edge と、Firefox で確かめる。

## RPG ツクール MV、MZ

1. `field.ogg` を、プロジェクトの `audio/bgm` フォルダに置く。
2. マップの設定で、BGM の自動演奏に `field` を指定する。
3. テストプレイを始め、40 秒以上聴いて、継ぎ目を 2 回通す。

ファイルに記録した `LOOPSTART` と `LOOPLENGTH` が使われるため、ほかの設定はない。

## Godot 4（参考、未確認）

### WAV

1. `field.wav` をプロジェクトに置き、インポートの設定で Loop Mode が「Detect From WAV」になっていることを確かめる。ファイルのループ情報が使われる。
2. `AudioStreamPlayer` に割り当て、40 秒以上再生する。

### Ogg

Godot は `LOOPSTART` と `LOOPLENGTH` を使わない。インポートの設定でループだけを有効にすると、ファイルの末尾まで再生してから戻るため、継ぎ目がずれる。次のスクリプトで、ループの終わりも指定する。

```gdscript
extends AudioStreamPlayer

# rmm render の結果の loop と sample_rate
const LOOP_START := 195227
const LOOP_LENGTH := 641454
const SAMPLE_RATE := 44100.0
const BEATS := 100

func _ready() -> void:
	var ogg := load("res://field.ogg") as AudioStreamOggVorbis
	ogg.loop = true
	ogg.loop_offset = LOOP_START / SAMPLE_RATE
	# ループの終わりは拍数とテンポで決まるため、終わりの時刻が合う値を求める
	ogg.beat_count = BEATS
	ogg.bpm = 60.0 * BEATS * SAMPLE_RATE / (LOOP_START + LOOP_LENGTH)
	stream = ogg
	play()
```

`BEATS` は計算のための値で、曲の拍数と合わせる必要はない。インポートの設定の BPM では細かい小数を指定できない場合があるため、スクリプトで設定する。

この手順は Godot の公式の説明（[AudioStreamOggVorbis](https://docs.godotengine.org/en/stable/classes/class_audiostreamoggvorbis.html)、[ResourceImporterWAV](https://docs.godotengine.org/en/4.4/classes/class_resourceimporterwav.html)）を基にしており、実際の Godot では確認していない。初版の合格条件には含めない。

## MIDI（参考、音楽ソフトでは未確認）

内容は mido で照合済みで、音楽ソフトでの確認は初版の合格条件に含めない。

1. `field.mid` を、別のシーケンサや楽譜作成ソフトで開く。
2. 曲名、トラック名、テンポ（132）、拍子（4/4）、小節数（10）を確かめる。
3. 再生し、旋律、伴奏、ドラムの音高とリズムが WAV と同じであることを確かめる。音色は受け取る側の音源で変わる。

## 確認の記録

| 日付 | 利用先と版 | 確認した人 | 結果 |
| --- | --- | --- | --- |
| 2026-12-17 | アプリ内のブラウザ（Chromium 系） | AI | 自動の確認はすべて合格。Ogg の継ぎ目の音の差は 3 %。耳での確認はしていない |
| 2026-12-20 | アプリ内のブラウザ（Chromium 156） | AI | 「水底の遺跡」で、自動の確認はすべて合格。Ogg の継ぎ目の音の差は 6.45 %。耳での確認はしていない |
| 2026-12-17 | RPG ツクール（版は未記録） | 利用者 | 問題なし |
| 2026-12-17 | ブラウザ（種類と版は未記録） | 利用者 | 問題なし |
