# 04 曲 JSON の形式

項目定義は確定（R03、R08、D01～D05、D12）。「版 2」と書いた項目は第 2 版で加えるもので、[実装計画](11-ImplementationPlan.md) の段階 9～11 で順に使えるようになる。値の意味と範囲は [基本仕様](02-Specification.md)、決定の理由は [仕様決定項目](03-Decisions.md) に示す。項目名は [コマンド仕様](05-Commands.md) でも共通に使う。

## ファイル全体の規則

- 項目名と選択肢の値は、英語の小文字、数字、`_` で統一する。
- 未知の項目、重複した項目名、範囲外の値はエラーとする。自由な書き込みには `memo` を使う。
- 保存時は省略せずにすべての項目を書く。読み込み時は、必須でない項目の省略を認め、初期値で補う。初期値は同じ版の間は変えない。
- 音符の `glide`、`glide_from`、`legato` と、音色の `name` だけは、初期値なら保存時に省く。音符の多い曲のファイルと、AI が読む量が増えることを防ぐ。
- 差分を見やすくするため、音符は 1 つを 1 行に書き、開始 tick、音高の順に並べる。
- テンポ、拍子、変化曲線、ドラムの鍵も、位置または鍵の順に並べて保存する。
- 小数は、テンポを 3 桁、その他を 4 桁に丸めて保存する。
- 曲名と、トラックと音色の表示名は、改行などの制御文字を含まない 1～200 文字とする。
- 位置と長さは 3,840,000 tick（400 BPM で 20 分）までとする。

## 項目定義

### 楽曲

| 項目 | 必須 | 内容 | 初期値 |
| --- | --- | --- | --- |
| `format` | 必須 | 常に `"retro_music_master"` | |
| `version` | 必須 | 形式の版。現在は 2。版 1 は、読み込み時に追加項目を初期値で補い、次の保存で 2 にする | |
| `revision` | 必須 | 更新番号。新規作成で 1 とし、コマンドでも GUI でも保存のたびに 1 増やす | |
| `engine_version` | | 最後に保存したときの合成エンジンの版 | `null` |
| `next_note` | 必須 | 次に付ける音符 ID の番号。削除した ID を再利用しないために使う | |
| `name` | 必須 | 曲名。日本語も使える | |
| `memo` | | 自由な書き込み | `""` |
| `volume` | | 全体音量 | 0.5 |
| `length` | | 曲末の tick。`null` は、最後の音符が終わる小節の末尾 | `null` |
| `maximum_minutes` | | 曲の長さの上限（分）。1～20 の整数 | 20 |
| `loop_start` | | ループ開始点の tick。`null` はループなし | `null` |
| `tempos` | | テンポの変更点。`start`、`bpm` を持つ | 0 tick に 120 |
| `meters` | | 拍子の変更点。`start`、`beats`（分子）、`unit`（分母）を持つ | 0 tick に 4/4 |
| `echo_settings` | | 版 2。エコーの設定。[効果の設定](#効果の設定版-2)に示す | 各項目の初期値 |
| `reverb_settings` | | 版 2。リバーブの設定 | 各項目の初期値 |
| `chorus_settings` | | 版 2。コーラスの設定 | 各項目の初期値 |
| `tones` | | 音色の並び | `[]` |
| `tracks` | | トラックの並び。画面の表示順を兼ねる | `[]` |

### 効果の設定（版 2）

トラックの送る量が 0 なら、設定に関係なく効果は掛からない。

| 項目 | 内容 | 範囲 | 初期値 |
| --- | --- | --- | --- |
| `echo_settings.time` | 繰り返しの間隔（tick）。曲頭のテンポで秒に直す | 1～3,840 | 360 |
| `echo_settings.feedback` | 1 回ごとに掛ける音量の値 | 0～0.95 | 0.6 |
| `echo_settings.repeats` | 繰り返しの回数 | 1～16 | 4 |
| `reverb_settings.time` | 響きの長さ（秒） | 0.1～5 | 1.5 |
| `reverb_settings.brightness` | 響きの明るさ | 0～1 | 0.5 |
| `chorus_settings.rate` | 揺れの速さ（Hz）。ループのある曲では、ループに合う最も近い速さに直して鳴らす | 0.1～5 | 0.8 |
| `chorus_settings.depth` | 揺れの幅（ミリ秒） | 0～10 | 3 |

エコーの `time` × `repeats` が 10 秒を超える場合は `out_of_range` とする。`chorus_settings.rate` は、書かれた値を変えずに保存する。

### 音色

| 項目 | 内容 |
| --- | --- |
| `id` | 曲内 ID。トラックとドラムの鍵の割り当てに使う |
| `name` | この曲だけの表示名。日本語も使える。付けていなければ書かない |
| `file` | `tones/` 内のファイル名。フォルダの区切りは含めない |
| `sha256` | 改行を LF に揃えた内容の SHA-256 |

音色の表示名は、次のように決める。

- 曲に `name` があれば、それを使う。なければ、音色 JSON の `name`（「ピアノ」など）を使う。音色のファイルを読めない場合は ID で示す。
- 版 1 の音色 JSON の `name` は、ファイル名と同じ値だった。今のプリセット音色と同じ音なら、プリセット音色の名前で示す。以前の曲も、ファイルを変えずに同じ名前で示すためである。
- 同じ名前の音色が複数あれば、並び順に「ピアノ」「ピアノ 2」と番号を付けて示す。番号は表示するときに付け、`name` には書かない。
- 差し替えでは、曲で付けた表示名を残す。

### トラック

| 項目 | 必須 | 内容 | 初期値 |
| --- | --- | --- | --- |
| `id` | 必須 | トラックの ID | |
| `name` | | 表示名。日本語も使える | `id` と同じ |
| `memo` | | 自由な書き込み | `""` |
| `type` | | `"tone"`（通常）または `"drum"`（ドラム） | `"tone"` |
| `tone` | 通常のみ必須 | 音色 ID | |
| `keys` | ドラムのみ | 鍵の割り当て。`key`（ノート番号）、`tone`、`pitch`（鳴らす音高。初期値 69）、`volume`（初期値 1）を持つ | `[]` |
| `mode` | | `"poly"`（和音）または `"mono"`（単音） | `"poly"` |
| `midi_program` | 通常のみ | MIDI 出力で使う General MIDI の音色番号。1～128 の整数。試聴と音声には影響しない | 81 |
| `volume` | | トラックの音量 | 1 |
| `pan` | | 左右の定位 | 0 |
| `echo`、`reverb`、`chorus` | | 版 2。それぞれの効果へ送る量。0～1 | 0 |
| `vibrato_rate` | 通常のみ | 版 2。ビブラートの速さ。0.1～20 Hz | 5.5 |
| `vibrato_delay` | 通常のみ | 版 2。音の始まりから揺れ始めるまでの時間。0～10 秒 | 0 |
| `pitch_curve` | 通常のみ | 音程の変化曲線 | `[]` |
| `volume_curve` | | 音量の変化曲線 | `[]` |
| `pan_curve` | | 版 2。`pan` に足す値の変化曲線。−1～1 | `[]` |
| `vibrato_curve` | 通常のみ | 版 2。ビブラートの深さの変化曲線。0～2 半音。点がなければ揺らさない | `[]` |
| `duty_curve` | 通常のみ | 版 2。矩形波の幅。1～99 % | `[]` |
| `noise_rate_curve` | 通常のみ | 版 2。ノイズの細かさ。50～22,050 Hz | `[]` |
| `modulation_curve` | 通常のみ | 版 2。FM の変調の深さ。0～2 | `[]` |
| `feedback_curve` | 通常のみ | 版 2。FM のフィードバックの強さ。0～1 | `[]` |
| `brightness_curve` | 通常のみ | 版 2。加算合成の明るさ。0～2 | `[]` |
| `notes` | | 音符の並び | `[]` |

音色の曲線（`duty_curve` から `brightness_curve`）の値は、音色 JSON の同じ項目を置き換える。範囲は合成エンジンの定義に合わせる。

変化曲線は `[ tick, 値, つなぎ方 ]` の並びとする。つなぎ方は `"linear"`（直線）または `"step"`（階段）とし、省略時は `"linear"` とする。

### 音符

| 項目 | 必須 | 内容 | 初期値 |
| --- | --- | --- | --- |
| `id` | 必須 | `n` と番号。ツールが付ける | |
| `start` | 必須 | 開始 tick | |
| `length` | 必須 | 長さ（tick） | |
| `pitch` | 必須 | ノート番号。ドラムトラックでは鍵の番号 | |
| `velocity` | | ベロシティ | 100 |
| `glide` | 通常のみ | 版 2。前の音の高さから滑る時間（tick）。0 は滑らない | 0 |
| `glide_from` | 通常のみ | 版 2。滑り始めるノート番号。`null` は前の音符の高さ | `null` |
| `legato` | 通常のみ | 版 2。`true` なら、前の音を鳴らし直さずにつなぐ | `false` |

曲の長さ、トラックや音符の数などの上限は [品質と試験](10-Quality.md) に示す。

## ID の規則

- 音色とトラックの ID は、英語の小文字で始まる 32 文字以内の英小文字、数字、`_` とする。音色どうし、トラックどうしで重複させない。Windows で使えないファイル名（`con`、`nul` など）は音色の ID に使えない。
- トラックの ID には、楽曲の項目名（`volume` など）と、`n` に数字が続く形を使えない。
- 音符の ID は曲全体で重複させない。移動や変更では変えず、削除しても再利用しない。

## 曲末より後の情報

テンポ、拍子、変化曲線の点は曲末より後にも置けるが、演奏には影響しない。音符より先にテンポなどを書く手順を妨げないためである。曲末を超える音符と、曲末以降のループ開始点はエラーとする。

## 記述例

```json
{
	"format": "retro_music_master",
	"version": 2,
	"revision": 3,
	"engine_version": "0.3.0",
	"next_note": 5,
	"name": "ステージ1",
	"memo": "",
	"volume": 0.5,
	"length": null,
	"maximum_minutes": 20,
	"loop_start": 0,
	"tempos": [ { "start": 0, "bpm": 120 } ],
	"meters": [ { "start": 0, "beats": 4, "unit": 4 } ],
	"echo_settings": { "time": 360, "feedback": 0.6, "repeats": 4 },
	"reverb_settings": { "time": 1.5, "brightness": 0.5 },
	"chorus_settings": { "rate": 0.8, "depth": 3 },
	"tones": [
		{ "id": "lead", "name": "主旋律のリード", "file": "lead-3f9a12c4.rtone.json", "sha256": "3f9a12c4…" },
		{ "id": "kick", "file": "kick-b07e55d1.rtone.json", "sha256": "b07e55d1…" }
	],
	"tracks": [
		{
			"id": "melody", "name": "主旋律", "memo": "", "type": "tone", "tone": "lead",
			"mode": "mono", "midi_program": 81, "volume": 1, "pan": 0,
			"echo": 0.4, "reverb": 0.2, "chorus": 0,
			"vibrato_rate": 5.5, "vibrato_delay": 0.3,
			"pitch_curve": [],
			"volume_curve": [ [ 0, 1, "linear" ], [ 1920, 0.5, "linear" ] ],
			"pan_curve": [], "vibrato_curve": [ [ 0, 0.3, "linear" ] ],
			"duty_curve": [ [ 0, 12.5, "step" ], [ 480, 50, "linear" ] ], "noise_rate_curve": [],
			"modulation_curve": [], "feedback_curve": [], "brightness_curve": [],
			"notes": [
				{ "id": "n1", "start": 0, "length": 480, "pitch": 72, "velocity": 100 },
				{ "id": "n2", "start": 480, "length": 240, "pitch": 76, "velocity": 110 }
			]
		},
		{
			"id": "drums", "name": "ドラム", "memo": "", "type": "drum",
			"keys": [ { "key": 36, "tone": "kick", "pitch": 69, "volume": 1 } ],
			"mode": "poly", "volume": 1, "pan": 0,
			"echo": 0, "reverb": 0.2, "chorus": 0,
			"volume_curve": [], "pan_curve": [],
			"notes": [
				{ "id": "n3", "start": 0, "length": 120, "pitch": 36, "velocity": 100 },
				{ "id": "n4", "start": 960, "length": 120, "pitch": 36, "velocity": 100 }
			]
		}
	]
}
```

ハッシュは先頭だけを示す。実際の曲では 64 桁をすべて書く。

滑りとレガートを使う音符は、次のように書く。

```json
{ "id": "n6", "start": 720, "length": 240, "pitch": 79, "velocity": 100, "glide": 60, "legato": true }
```
