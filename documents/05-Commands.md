# 05 コマンド仕様

コマンドの一覧、操作、結果の形式は確定（R01、R03、R08、R09、D05、D12、D13）。決定の理由は [仕様決定項目](03-Decisions.md)、項目名は [曲 JSON の形式](04-SongFormat.md) に示す。規則は RetroSoundMaster の `rsm` とできるだけ揃える。

## コマンド一覧

| コマンド | 役割 | 主な指定 |
| --- | --- | --- |
| `rmm create <曲>` | 空の曲を作る | `--name <曲名>` |
| `rmm show <曲>` | 曲の内容を返す | `--track <ID>`、`--from <位置>`、`--to <位置>`、`--target <場所>` |
| `rmm import-tone <曲>` | 音色 JSON を登録、差し替える | `--revision <番号>`、`--input <JSON>`、`--id <音色 ID>`、`--replace` |
| `rmm edit <曲>` | 指定箇所を変更する | `--revision <番号>`、`--operations <JSON>` または `--set <場所>=<値>` |
| `rmm add-pattern <曲>` | リズムの定番パターンを加える。詳細は [定番パターン](13-Patterns.md#コマンド) | `--revision <番号>`、`--source <音源>`、`--pattern <ID>`、`--bar <小節>`、`--bars <小節数>`、`--track <ID>`、`--replace` |
| `rmm check <曲>` | 保存せずに妥当性を調べる | |
| `rmm analyze <曲>` | 楽譜と音量の特徴を返す | `--track <ID>`、`--from <位置>`、`--to <位置>`、`--score-only` |
| `rmm render <曲>` | WAV または Ogg を書き出す | `--output <音声ファイル>`、`--rate`、`--quality`、`--loops`、`--fade`、`--track`。詳細は [音声出力仕様](08-AudioOutput.md) |
| `rmm export-midi <曲>` | MIDI を書き出す | `--output <MIDI ファイル>`、`--track <ID>`。詳細は [MIDI 出力仕様](07-MidiOutput.md) |
| `rmm copy <曲>` | 参照中の音色ごと別の曲フォルダへ複製する | `--output <曲>` |
| `rmm clean <曲>` | 参照されていない音色ファイルを削除する | `--revision <番号>` |
| `rmm info [<対象>]` | 項目、範囲、操作、記述例を返す | 対象は `song`、`operations`、`analysis`、`patterns`、`example`。省略すると、手順と音色の例の場所を返す |
| `rmm gui [<曲>]` | GUI を起動する | |
| `rmm work begin\|note\|end` | AI の作業中に、GUI の操作を止める。詳細は [作業状態](#作業状態) | `<内容>`（`begin`、`note` で必須） |

- `<曲>` には `.rmm.json` のパスを指定する。別の曲 JSON があるフォルダには `create` と `copy` で書き込めない。
- `create` は 120 BPM、4/4、音色とトラックのない曲を作る。`--name` を省くと、ファイル名から `.rmm.json` を除いたものを曲名とする。曲 JSON を置くフォルダが 1 階層だけない場合は作る。
- `show` は、既定で曲の設定、音色の概要、トラックごとの音符数を返し、音符の一覧は省く。`--track`、`--from`、`--to` のいずれかを指定すると、該当する音符も返す。`--target` を指定すると、`--set` と同じ書き方で示した場所の値だけを返す。PCM の波形データは返さない。
- `show` と `analyze` で範囲を絞った場合は、範囲を tick（`range`）と小節・拍（`range_at`）で示す。
- `import-tone` は、`--input` を繰り返すと、複数の音色を 1 回で登録する。`--id` は `--input` と同じ順に同じ数だけ並べ、すべて省くとファイル名から `.rtone.json` と先頭の番号（`049_` など）を除いたものを使う。1 つでも誤りがあれば何も登録しない。結果は、1 つの場合も `tones` に配列で返す。
- `import-tone` は、登録済みの ID ならエラーとする。`--replace` を指定すると、指定した音色をすべて差し替え、割り当ては維持する。結果の `level_db` には、C4 を最大の強さで 0.5 秒鳴らした実効値を示し、音色ごとの音量の差を比べられるようにする。`timbre` には、その音色で使える音色の曲線と、点がないときの値を示す。`show` の `tones` も同じとする。
- `import-tone` と `show` の `tones` の `name` には画面に示す音色の表示名、`memo` には音色 JSON の説明を返す。決め方は[曲 JSON の形式](04-SongFormat.md#音色)に示す。
- `gui` は起動するだけとし、画面を表示できた時点で結果を返す。
- `rmm --help` と `rmm --version` も結果を JSON で返す。対話入力は待たない。
- Git Bash では、`rmm.bat` のパスと引数の両方に空白があると、Windows 側の制約で起動できない。`rmm info` で、空白のない相対パスで呼ぶよう案内する。
- 相対パスは、コマンドを実行したフォルダを基準とする。入力 JSON は UTF-8 とし、BOM があっても読む。`--operations -` で標準入力から読む。
- ファイルを書き込む、または削除するコマンドでは、`--dry-run` を指定すると、結果だけを返して何も変えない。
- `render`、`export-midi` は、既存ファイルがあればエラーとする。`--force` を指定すると上書きする。`create` と `copy` では既存の曲を上書きできない。
- `copy` で作る曲の更新番号は 1 とする。使えない音色がある場合は、その音色ファイルを除いて複製し、警告する。
- `clean` が削除するのは、本ツールが付けた名前の音色ファイルだけとする。利用者が置いた別のファイルは残す。
- 他の保存が 30 秒以内に終わらない場合は、何も変えずに `write_failed` を返す。

## 更新番号と競合

- `edit`、`import-tone`、`clean` では `--revision` を必須とし、最後に読んだ更新番号を渡す。保存されている番号と違う場合は、何も変えずに `revision_conflict` を返す。AI は `show` で読み直し、人間の修正を踏まえて編集し直す。
- 成功すると新しい更新番号を返す。続けて編集する場合はその番号を渡す。`clean` は曲 JSON を変えないため、番号も変わらない。
- 同じコマンドを再実行しても番号が合わないため、音符は二重に入らない。結果を受け取れなかった場合は、`show` で適用済みかを確かめる。
- 番号の照合から曲 JSON の置き換えまでは、GUI と他のコマンドの保存を待たせる。

## 作業状態

AI の作業中は、GUI を暗くして人間の操作を止める。画面の動作は [GUI 仕様](06-GUI.md#ai-の作業中の表示) に示す。

| コマンド | 内容 |
| --- | --- |
| `rmm work begin "<内容>"` | 作業を始め、内容を GUI に表示する。作業中なら内容だけを変える |
| `rmm work note "<内容>"` | 表示する内容を変える |
| `rmm work end` | 作業を終え、GUI の操作を戻す。作業中でなくても成功とし、作業中だったかを `ended` で返す |

- `begin` を呼ばずに `create`、`import-tone`、`edit`、`copy`、`clean` を実行した場合も、自動で作業を始める。曲を変えないコマンドと `--dry-run` では始めない。
- 作業は、複数のコマンドにまたがって `end` まで続く。コマンドが失敗しても、AI がやり直すまで続ける。
- 作業中のコマンドは、`show` や `render` も含めて、AI が動いている時刻を記録する。最後の記録から 5 分が過ぎたら、中断したものとして自動で解除する。解除後に AI が曲を変えると、もう一度作業を始める。
- 開いている画面に未保存の変更がある場合、`begin` と、作業を始めていない状態で曲を変えるコマンドは、画面で扱いが決まるまで待つ。「保存して始める」か「保存せずに始める」が選ばれたら続ける。「始めさせない」が選ばれるか、保存に失敗したら `work_refused`、90 秒の間に答えがなければ `work_waiting` で断り、何も変えない。AI は、利用者に確かめてからやり直す。未保存の変更がなければ、待たずに始める。
- 待っている間の状態は `requested` とする。ほかのコマンドが待っている間の `begin` は、`work_waiting` で断る。
- 人間が GUI で強制解除した後は、曲を変えるコマンドを `work_released` で断り、何も変えない。AI は利用者に確かめ、`begin` からやり直す。`end` の後の新しい作業は断らない。
- 内容は 1～200 文字とし、改行は空白に直す。
- 状態は、ツールのフォルダの `.rmm/work.json` に置く。曲ごとには分けず、同じツールで開いたすべての GUI の操作を止める。
- 表示のための状態であり、保存の競合は更新番号と保存時のロックで防ぐ。状態を記録できない場合も、曲の変更は続ける。
- 応答の終了などのときに、AI のアプリのフックから `tools/end_work.bat` を呼び、作業を終える。作曲で使う RetroSoundMaster が隣にあれば、その作業も終える。

| AI | 設定 | 呼び出すとき |
| --- | --- | --- |
| Claude Code | `.claude/settings.json` | 応答の終了、API のエラーによる中断、セッションの終了。利用者が応答を途中で止めた場合は呼ばれない |
| Codex | `.codex/hooks.json` | 応答の終了、利用者による中断、セッションの終了。利用者が Codex の `/hooks` で内容を確かめ、信頼するまでは動かない |
| その他 | なし | `rmm work end` か、5 分の自動の解除、強制解除で戻す |

- ツールの場所は `end_work.bat` 自身の場所から求め、AI ごとに違う環境変数に頼らない。Codex はツールの場所を伝えないため、Git の別名を使い、リポジトリの直下で実行する。この書き方は、シェルの種類と作業フォルダの深さによらず動く。
- 呼ばれた時刻、AI、イベント、結果を `.rmm/end_work.log` に新しいものから 50 件まで残す。フックが動いていない場合は、記録が増えないことで分かる。失敗した場合は、終了コード 1 と標準エラー出力で AI のアプリにも伝える。
- 終了コード 2 は、AI に応答を続けさせる意味になるため返さない。Codex が誤りとして扱うため、標準出力には何も書かない。Codex の中断とセッションの終了では、制限時間が 3 秒までに限られる。

## 音符の書き方

| 値 | 書き方 | 例 |
| --- | --- | --- |
| 位置 | tick の整数、または「小節:拍」「小節:拍:tick」の文字列 | `720`、`"1:2"`、`"1:2:240"` |
| 長さ | tick の整数 | `240` |
| 音高 | ノート番号、または音名 | `76`、`"E5"`、`"F#4"`、`"Bb3"` |

- 小節と拍は 1 から、拍の中の tick は 0 から数える。1 拍は拍子の分母の音符とし、6/8 なら八分音符（240 tick）になる。存在しない拍と、1 拍の長さ以上の tick はエラーとする。
- 位置は、その操作の時点の拍子で tick に換算する。拍子を変える操作は先に書く。拍子の並び（`meters`）の中の位置だけは、その並びで前に書いた拍子を使って換算する。
- 位置の書き方は、音符のほか、曲の長さ、ループ開始点、テンポ、拍子、変化曲線、範囲の指定でも使える。`"9:1"` を曲の長さに指定すると、8 小節の曲になる。
- 音名は C4 を 60 とする。保存時は tick とノート番号に統一する。`show` では、音符に小節・拍の `at` と音名の `note` を添える。この 2 項目は入力には使えない。

## 変更

### `--set` による変更

```powershell
rmm edit stage1\stage1.rmm.json --revision 3 --set melody.volume=0.8 --set n2.pitch=F5
```

- 場所は、楽曲の項目名（`loop_start`）、効果の項目名（`reverb_settings.time`。版 2）、トラック ID と項目名（`melody.volume`）、音符 ID と項目名（`n2.pitch`）で指定する。
- 値は JSON として解釈し、できない場合は文字列とみなす。`.8` のように先頭の 0 を省いた数値も認める。配列も指定できるが、端末によって引用符が取り除かれるため、操作ファイルを勧める。
- ID、`format`、`version`、`revision`、`engine_version`、`next_note`、トラックの `type`、音色とトラックの並びは変更できない。音符の並びは、`set` では置き換えられない。`replace_notes` を使う。

- 効果の設定は、1 項目ずつ変えることも、`reverb_settings` のように 1 組をまとめて変えることもできる。まとめて変えるときに書かなかった項目は、初期値になる。

### 操作ファイルによる変更

```json
{
	"operations": [
		{ "op": "add_track", "track": { "id": "melody", "tone": "lead", "mode": "mono" } },
		{
			"op": "add_notes", "track": "melody",
			"notes": [
				{ "start": "1:1", "length": 480, "pitch": "C5" },
				{ "start": "1:2", "length": 240, "pitch": "E5", "velocity": 110 }
			]
		},
		{ "op": "copy_notes", "track": "melody", "from": "1:1", "to": "2:1", "at": "2:1", "times": 3 }
	]
}
```

| `op` | 内容 | 項目 |
| --- | --- | --- |
| `set` | 値を設定する | `path`、`value` |
| `unset` | 初期値に戻す。必須項目には使えない | `path` |
| `add_track` | トラックを追加する。音符も一緒に書ける | `track`、`index`（省略時は末尾） |
| `move_track` | 表示順を変える | `id`、`index` |
| `remove_track` | トラックを音符ごと削除する | `id` |
| `set_key` | ドラムの鍵の割り当てを追加、変更する | `track`、`key`、`tone`、`pitch`、`volume` |
| `remove_key` | ドラムの鍵の割り当てを削除する | `track`、`key` |
| `add_notes` | 音符を追加する | `track`、`notes` |
| `replace_notes` | トラックの音符をすべて置き換える | `track`、`notes` |
| `update_notes` | 音符ごとに、指定した項目だけを変える | `notes`（`id` と変える項目） |
| `move_notes` | 音符をまとめて移動、移調する | 対象、`ticks`、`semitones` |
| `copy_notes` | 音符を別の位置やトラックへ複製する | `track`、`from`、`to`、`at`、`to_track`、`semitones`、`times` |
| `remove_notes` | 音符を削除する | 対象 |
| `set_velocity` | 音符の強さをまとめて変える | 対象、`velocity`、`add`、`scale` のうち 1 つ |
| `edit_curve` | 変化曲線の範囲の中だけを置き換える | `path`、`from`、`to`、`points` |
| `add_vibrato` | 音程の曲線に、揺れを足す | `track`、`from`、`to`、`depth`（初期値 0.3 半音）、`period`（初期値 160 tick） |
| `add_slide` | 音程の曲線に、滑り上がりや滑り落ちを足す | `track`、`from`、`to`、`from_semitones`、`to_semitones`（初期値 0） |
| `set_tone_name` | 音色の表示名を変える。割り当てに使う音色 ID は変わらない。`null` は、音色 JSON の `name` に戻す | `id`、`name` |
| `remove_tone` | 音色の登録を削除する。使用中ならエラーとする | `id` |

- 「対象」は、`ids`、または `track` と `from`、`to` で指定する。範囲には、`from` 以上 `to` 未満で始まる音符を含める。該当する音符がない場合はエラーとする。
- `copy_notes` の `times` は繰り返しの回数とし、2 回目以降は `from` から `to` までの長さずつ後ろに置く。元の音符は残す。変化曲線は複製しない。滑りとレガートの指定は複製し、`semitones` は `glide_from` にも足す。`move_notes` の `semitones` も同じとする。ドラムトラックへ複製する場合は、指定を除く。
- `replace_notes` は、トラックの設定と変化曲線を変えない。前の音符は削除し、新しい音符に新しい ID を付ける。`notes` が空なら、すべて削除する。
- `edit_curve` は、版 2 で加えた曲線にも使える。音色の曲線に点がない場合、`edit_curve` の範囲の外は、音色 JSON の値で補う。そのときの音色が曲線に対応していないか使えない場合は、`out_of_range` とする。
- `index` は 1 から数える。テンポ、拍子、変化曲線は、`set` では全体を 1 つの値として置き換える。
- `set_velocity` の結果は四捨五入し、1～127 に収める。収めた音符は結果の `limited` に示す。
- `edit_curve`、`add_vibrato`、`add_slide` は、`from` 以上 `to` 未満の値だけを変える。範囲の外の値を保つため、必要なら境目に点を補う。
  - `edit_curve` の範囲の中では、最初の点より前と最後の点より後は、その点の値とする。`points` が空なら範囲の点を消し、前後の値を直線で結ぶ。
  - `add_vibrato` と `add_slide` は、元の曲線の値に足す。`add_vibrato` は元の音程から始まり、上下に `depth` ずつ揺れて元に戻る。範囲は `period` 以上の長さとする。
  - `add_slide` は、`from` で `from_semitones`、`to` で `to_semitones` だけずれるように直線で動かし、`to` で元の値に戻す。
  - `edit_curve` と、元の音程に戻らない `add_slide` の範囲が曲末まで届く場合は、最後の値を余韻にも保つ。
- `set_key` で割り当て済みの鍵を指定した場合、書いていない項目は変えない。
- すべての操作を適用した後の状態を検証する。途中の音符の重なりは問わない。1 つでも失敗した場合は何も変えず、何番目の操作かを `operation` で示す。

## 結果の形式

標準出力に、UTF-8 の JSON を 1 つだけ返す。

```json
{
	"ok": true,
	"result": {
		"file": "stage1/stage1.rmm.json",
		"revision": 4,
		"saved": true,
		"changed": [ { "operation": 1, "path": "melody.volume", "before": 1, "after": 0.8 } ],
		"added": [ { "operation": 2, "track": "melody", "notes": [ "n5", "n6" ] } ],
		"removed": []
	},
	"warnings": []
}
```

`changed`、`added`、`removed` には、何番目の操作かを `operation` で示す。

- `added` の音符 ID は入力した順に並べる。`add_track` では、音符がなくても `track` を示す。
- `move_notes` の `changed` は、音符ごとの値の代わりに、対象の ID を `notes`、移動した量を `ticks` と `semitones` で示す。
- `set_velocity` の `changed` は、対象の ID を `notes`、変更前後の最小値と最大値を `velocity_before` と `velocity_after` で示す。
- `edit_curve`、`add_vibrato`、`add_slide` の `changed` は、`path`、`range`、変更前後の点の数（`points_before`、`points_after`）を示す。点の値は `show --target` で確かめる。
- `removed` は、音符とトラックの削除では `track` と `notes`、音色の削除では `tone` を示す。

`--dry-run` では `saved` を `false` とし、更新番号は変えない。失敗した場合は、見つかった誤りをまとめて返す。誤りは 50 件までとし、残りの件数を `omitted_errors` で示す。

```json
{
	"ok": false,
	"errors": [
		{
			"code": "note_overlap",
			"operation": 2,
			"path": "melody",
			"value": [ "n2", "notes.1" ],
			"message": "トラック「melody」で、E5 の音符が 1:2 から重なっています。"
		}
	]
}
```

`code` と `message` は必ず含め、`path`、`value`、`allowed`、`operation`、`file`、`line`、`column`、`suggestion` は該当する場合に含める。まだ ID のない音符は、`notes.1` のように操作内の順番で示す。`copy_notes` で複製した音符は、元の音符の ID で示す。

### 終了コード

| コード | 意味 | AI の対応の例 |
| --- | --- | --- |
| 0 | 成功。警告がある場合も含む | 警告を確認する |
| 1 | 曲や音色の内容の誤り | 内容を直して再実行する |
| 2 | 引数の誤り | 引数を直して再実行する |
| 3 | ファイルの読み書きの失敗 | 保存先や `--force` を確認する |
| 4 | 必要なライブラリがない | 利用者にインストールを案内する |
| 5 | 内部エラー | 利用者に報告する |
| 6 | 更新番号の不一致 | 曲を読み直してから編集し直す |
| 7 | 作業状態の不一致 | 強制解除された場合や、画面で始めさせなかった場合は、利用者に確かめてから `work begin` でやり直す |

### 主なエラーと警告

| `code` | 内容 | 終了コード |
| --- | --- | --- |
| `invalid_json`、`unsupported_version`、`missing_field`、`unknown_field`、`invalid_type`、`out_of_range` | 形式や値の誤り。音域外と曲末を超える音符も含む | 1 |
| `unknown_reference`、`duplicate_id` | 存在しない ID、ID の重複 | 1 |
| `note_overlap` | 同じ高さの音符、または単音トラックの音符の重なり | 1 |
| `unassigned_key`、`key_in_use`、`tone_in_use` | 割り当てのない鍵の音符、使用中の鍵や音色の削除 | 1 |
| `meter_mismatch`、`source_mismatch` | 定番パターンの拍子と範囲の拍子の違い、既存のトラックに割り当てた音色と音源の違い | 1 |
| `meter_not_at_bar` | 小節の先頭にない拍子の変更点 | 1 |
| `invalid_tone` | 登録する音色 JSON の誤り。音声の書き出しでは、音色ファイルの欠落や破損も含む | 1 |
| `too_many_channels`、`midi_key_overlap` | MIDI のチャンネル不足、ドラムトラック間での同じ鍵の重なり | 1 |
| `invalid_argument` | 引数の誤り | 2 |
| `file_not_found`、`file_exists`、`read_failed`、`write_failed` | ファイルの読み書きの失敗 | 3 |
| `library_missing`、`library_broken` | ライブラリの未導入、読み込みの失敗 | 4 |
| `internal_error` | 内部エラー | 5 |
| `revision_conflict` | 更新番号の不一致。現在の番号を `allowed` で示す | 6 |
| `work_released`、`not_working` | 人間による強制解除の後の変更、作業中でないときの `work note` | 7 |
| `work_refused`、`work_waiting` | 未保存の変更がある画面で、作業を始めさせなかった、または答えがなかった | 7 |
| `invalid_pattern` | 使えない定番パターンのデータファイル | 警告 |
| `clipping`、`unknown_pitch`、`tone_unavailable`、`engine_version_changed`、`pitch_limited`、`expression_ignored` | 音割れ、音高が不明な PCM、使えない音色、エンジンの版の違い、20 Hz への制限、条件に合わず無視した表現（版 2）。MIDI 出力の警告は [MIDI 出力仕様](07-MidiOutput.md) に示す | 警告 |

## 分析

| 範囲 | 項目名 | 内容 |
| --- | --- | --- |
| 全体 | `duration` | 余韻を除く曲の長さ（秒） |
| 全体 | `peak_db`、`clipping`、`safe_volume` | 最大振幅、音割れの有無、収まる全体音量 |
| 小節ごと | `bar`、`level_db` | 小節番号、全体の音量（実効値） |
| 小節ごと | `beats` | 各拍の先頭で鳴っている音名。低い順に並べる |
| 小節・トラックごと | `notes`、`lowest`、`highest`、`level_db` | 始まる音符の数、最低音、最高音、音量 |
| 全体 | `clashes` | 半音でぶつかる音符の組、位置、長さ。120 tick 以上重なるものを示す |
| 全体 | `loop` | 版 2。ループのある曲で、継ぎ目のために延ばす長さ（T の秒数、`extension`）、その最も大きな原因（`cause`。余韻は `tail`、開始点をまたぐ音は `crossing`、開始点の最初の音符の滑りは `glide`）、トラック（`track`）、響きを足した効果（`effect`。なければ `null`） |
| 全体 | `loop_gaps` | 版 2。曲末と開始点で値が違う変化曲線の場所と、両方の値。`path`、`end`、`start` で示す。意図した変化かを確かめるための参考情報とし、警告にはしない |

- 楽譜の値は音符から求める。`beats` と `clashes` には、ドラムトラックと音高のない音色を含めず、変化曲線と余韻も反映しない。`clashes` は参考情報とし、警告にはしない。
- `clashes` は 50 件までとし、残りの件数を `omitted_clashes` で示す。
- 小節ごとのトラックの値は `tracks` の中に ID ごとに示す。始まる音符も音もないトラックは省く。
- `level_db` は、左右の音を合わせた実効値とする。
- 曲末までを調べる場合の最大振幅には、曲末の後の余韻と、ループの継ぎ目の後の重なりも含め、`render` の結果と一致させる。
- 音量の値は、`render` と同じ合成とミックスの結果から求める。無音の場合は `null` とする。使えない音色がある場合は、その音色を無音とし、警告する。
- 全体の値も、`--track`、`--from`、`--to` で絞った範囲から求める。音符のある小節を途中から始める場合は、前から続く音と余韻も含める。
- 小節・トラックごとの `level_db` には、そのトラックから送った効果の響きを含める。
- 1 回に返す小節は 32 までとし、続きがあれば次の位置を `next_from` で示す。`--score-only` を指定すると、合成せずに楽譜の値だけを返す。

## AI による作成の流れの例

```powershell
rmm info operations
rmm work begin "ステージ1の曲を作成中"
rmm create stage1\stage1.rmm.json --name ステージ1
rmm import-tone stage1\stage1.rmm.json --revision 1 --input lead.rtone.json --input bass.rtone.json
rmm edit stage1\stage1.rmm.json --revision 2 --operations intro.json
rmm analyze stage1\stage1.rmm.json
rmm work end
rmm gui stage1\stage1.rmm.json
rmm work begin "伴奏を修正中"
rmm show stage1\stage1.rmm.json --track melody
rmm edit stage1\stage1.rmm.json --revision 4 --operations fix.json
rmm render stage1\stage1.rmm.json --output stage1.wav
rmm work end
```

この例では、人間が GUI で 1 回保存したため、更新番号が 3 から 4 に進んでいる。

## 初版の対象外

- MML などの独自の文字列による入力
- 競合した編集の自動統合
- 小節の挿入と削除によって、後ろの内容をまとめてずらす操作
- コマンドからの試聴、複数の曲の一括処理
