# 同梱する合成エンジン

RetroSoundMaster と共有する合成エンジン `retro_synth` の wheel を置く。規則は [実行環境](../documents/09-Environment.md) に示す。

| 項目 | 内容 |
| --- | --- |
| ファイル | `retro_synth-0.3.0-py3-none-any.whl` |
| 版 | 0.3.0 |
| 元 | RetroSoundMaster の `packages/retro_synth` |
| 元のコミット | `a33cb69362006599a1a11abdab9ceffeb5b55b43` |
| SHA-256 | [SHA256SUMS](SHA256SUMS) に示す。`setup.bat` が導入前に照合する |

## 更新の手順

1. RetroSoundMaster 側でエンジンの版を上げ、コミットする。
2. そのコミットの `packages/retro_synth` を `git archive` で取り出し、`SOURCE_DATE_EPOCH` にコミットの時刻（`git log -1 --format=%ct`）を設定して、`pip wheel --no-deps` で wheel を作る。同じコミットからは同じハッシュの wheel ができる。
3. このフォルダの wheel を差し替え、`SHA256SUMS` とこの表を更新する。wheel は 1 つだけ置く。
4. `setup.bat` を実行し、基準音との差を確かめる。
