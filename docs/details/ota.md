# OTA による更新の実装仕様

[[_TOC_]]

この文書は、[機能仕様書](../architecture.md#2-機能と実装仕様書)の機能「OTA による更新」の実装仕様書です。仕様書キーは `OTA` で、試験は `IREF-OTA-001`〜`004`・`013`〜`015` です（[試験仕様](../test-specification.md)）。面の番地と大きさは、[資源の配分](../architecture.md#72-code-flash-の分け方)にあります。

## 1. 決まり

| 番号 | 決まり | 対象 |
|---|---|---|
| 1 | AWS IoT Jobs から、OTA の job を受け取る | 全基板 |
| 2 | MQTT でファームウェアを block ごとに受け取り、反対側の面（buffer 面）に書く | 全基板 |
| 3 | 受け取り終えたら file を閉じ、署名を確かめる。イメージのリリース番号が、実行中のイメージより大きいことも確かめる | 全基板 |
| 4 | 署名と版が合えば再起動する。面の切り替えは、boot loader が行う | 全基板 |
| 5 | boot loader は、data flash の LittleFS にある署名者の公開鍵で、起動する image の署名（`sig-sha256-ecdsa`）を確かめ、合わない image を起動しない。組み込みの鍵へは戻らない。リリース番号が実行中のイメージより大きくない image も起動せず、消去する | 全基板 |
| 6 | 新しい版で起動し、版を UART に出す | 全基板 |
| 7 | 新しい版が今の版より高い事を確かめて受け入れ、更新を確定する | 全基板 |
| 8 | どこかで失敗した時は、決まった失敗の行を出す。新しい版を確定しない | 全基板 |
| 9 | main 面にアプリが無い時、boot loader は UART でファームウェア（`userprog.rsu`）を受け取り、署名を確かめて書く | RX671 |
| 10 | 更新後のアプリは、更新を受け入れる直前に、起動してからの heap の最小の空きを UART に出す | 全基板 |
| 11 | FreeRTOS+TCP の network buffer の最小の空きを UART に出す。RX671 は、Wi-Fi の buffer の最大の使用と、失敗の回数も出す | RX72N・RX671 |
| 12 | 新しい版が AWS IoT Core から応答を受け取るまで、元の版を残す。応答を受け取ったら元の版を消去し、更新を確定する。消去に失敗した時は、更新の成功を通知せずに、元の版に戻る | 全基板 |
| 13 | 確定しないまま 3 回起動した時と、600 秒以内に確定できない時は、元の版に戻る。元の版は、更新の失敗を AWS に通知する | 全基板 |
| 14 | 約 35 秒の間、割り込みが止まると、ウォッチドッグで再起動し、`Restarted by the watchdog.` を出す | 全基板 |

## 2. 流れ

1. 更新用のファームウェアを、基準より高い版で build し、署名して S3 に置き、OTA の更新（job）を作る。版は `tools/ci/tests.json` の `ota_candidate_version`。
2. 基板は、基準の版のアプリで起動し、AWS IoT Core につなぐ（[MQTT の実装仕様](mqtt.md)）。
3. OTA の demo（`CP-12`）が job を受け取る（決まり 1）。
4. MQTT のファイル転送で block を受け取り、`r_flash_rx` で buffer 面に書く（決まり 2）。
5. 最後の block のあと、file を閉じ、署名とリリース番号を確かめる（決まり 3。`Common/ports/ota_pal/ota_pal.c`）。
6. software reset で再起動する（決まり 4）。この時点では、元の版の面のまま。
7. boot loader が buffer 面の image の署名とリリース番号を確かめ、面を切り替えて、新しい版を起動する（決まり 5）。
8. 新しい版のアプリが版を出し（決まり 6）、AWS IoT Core から job を受け取ると、元の版を消去する（決まり 12）。版が高い事を確かめて受け入れ、更新を確定する（決まり 7）。

### 元の版に戻る流れ

新しい版が 8 に進めない時は、元の版に戻ります（決まり 13）。処理は、boot loader と [`Common/ports/ota_pal/ota_trial.c`](../../Common/ports/ota_pal/ota_trial.c) にあります。

1. boot loader は、新しい版を試す間、元の版を buffer 面に残す。起動の回数をスタンバイ RAM に数え、起動の前にウォッチドッグを動かす。
2. 新しい版が途中で止まると、ウォッチドッグで再起動する（決まり 14）。
3. 3 回起動しても確定しない時、新しい版が 600 秒で断念した時、または元の版の消去に失敗した時は、boot loader が元の版に切り替え、新しい版を消去する。
4. 元の版は、同じ job を AWS から受け取り、`OTA is failed!` を出して、失敗を通知する。

消去の失敗で元の版が壊れた時は、元の版に戻れません。boot loader は、残りを消去して新しい版を起動し、新しい版が更新の成功を通知します。

更新の直後に回線が切れていると、正常な新しい版でも元の版に戻ります。その場合は、更新をやり直します。時間は `OTA_TRIAL_SECONDS` で変えられます。スタンバイ RAM の先頭 16 バイトは、この処理だけが使います。詳しくは [boot loader の設計書](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/bootloader/submodule/-/blob/main/docs/architecture.md#更新の確認)にあります。

リリース番号は、アプリの版 x.y.z を 1 つの数（`0xXXYYZZZZ`）にしたものです。イメージのメタデータの先頭（`sequence_number`）にあり、署名の対象に入っています。[`tools/release_number.py`](../../tools/release_number.py) が計算し、イメージを作るスクリプトが書きます。番号を指定しないと、イメージの作成はエラーになります。

署名か版に問題がある時は、次のように更新を中止します（決まり 8）。

- job に署名が無い: ダウンロードせずに失敗を AWS に通知し、リセットせずに次の job を取りに行く。
- 署名が合わない: 5 で失敗を AWS に通知して、再起動する。boot loader も受け取った image を検証して拒否し、元の版を起動する。
- 同じ版か古い版: 署名が合わない時と同じ。アプリが番号を比べて中止し、boot loader ももう一度比べて、起動せずに消去する。

| 項目 | RX72N | RX65N | RX671 |
|---|---|---|---|
| 基準の版 → 更新の版 | 0.9.2 → 0.9.3 | 0.9.4 → 0.9.99 | 0.1.0 → 0.1.1 |
| 認証情報とコード署名の証明書の入れ方 | UART の CLI。TSIP は包んだ鍵も送る | UART の CLI（専用の設定スクリプト）。TSIP は包んだ鍵も送る | provisioner の CLI。署名者の公開鍵も入れる。TSIP は包んだ鍵も送る。認証情報は build に入れない |
| 最初のアプリの書き込み | 書き込み器で書く | 書き込み器で書く | boot loader が UART で受け取る（決まり 9） |
| thing | 試験ごとに作る | software は試験ごとに作る。TSIP は基板に固定の thing を元に作る | software は試験ごとに作る。TSIP は基板に固定の thing を使う |

## 3. UART に出す行

試験の合否は、次の行で決めます（[試験仕様](../test-specification.md#ota)）。行の文字列を変える時は、この表と試験のスクリプトを同じ MR で直します。

| 決まり | 行の文字列 |
|---|---|
| 1 | `Received OTA Job.` |
| 2 | `Starting The Download.`、`Downloaded block <N> of <M>.` |
| 3 | `Close file event Received` |
| 4 | `Activate Image event Received`、`software reset...` |
| 5 | boot loader の `integrity check scheme = sig-sha256-ecdsa`、`on code flash integrity check...OK`、`jump to user program`。合わない時は `integrity check...NG`、`not found; refusing to boot.` |
| 6 | `Application version <版>` |
| 7 | `New image has higher version than current image, accepted!`、`Accepted and committed final image.`、`OTA Completed successfully!` |
| 8 | `signature verification failed`、`Failed to decode the image signature`、`Failed to parse the job document`、`Unable to create the OTA file`、`OTA job failed`、`OTA is failed`、`Rejected image.`、`Aborted image.`、`The new image cannot be booted, rollback to old image`、boot loader の `error occurred. please reset your board.` など。全部の一覧は [`tools/test_ota.py`](../../tools/test_ota.py) の `ERROR_PATTERNS` と [`tools/bg96_ota_monitor.py`](../../tools/bg96_ota_monitor.py) |
| 9 | `Loading user code signer public key from LittleFS:`、`start installing user program.`、`send "userprog.rsu" via UART.`、`completed installing firmware.`、`update LIFECYCLE_STATE` |
| 10 | `Smallest free heap since the start: <B> bytes` |
| 11 | RX72N: `Network buffers: <今の空き> lowest <最小の空き>`（FreeRTOS+TCP が、数が変わった時に出す）。RX671: `[RX671_OTA_CAPACITY] minheap=<B> minnbuf=<個> whdmax=<個> tempfail=<回> permfail=<回> waitloop=<回>` |
| 12 | `The new image is on trial. It must reach AWS IoT Core within <秒> s.`、`The new image is permanent.`。消去に失敗した時は `The new image cannot be made permanent, rollback to old image` |
| 13 | boot loader の `is on trial. start <N> of 3.`、`the update did not confirm itself. return to the previous firmware.`、`the update was taken back`。元の版の `OTA is failed!` |
| 14 | `Restarted by the watchdog.` |

## 4. 決まりと試験の対応

| 決まり | 確かめるテスト番号 | 試験対象外の項目 |
|---|---|---|
| 1 | `IREF-OTA-001`〜`004` | RX72N・RX671 は、job の行を失った時、後の行の順序で代える証明で合格する事がある（[試験仕様](../test-specification.md#ota-の判定共通)） |
| 2 | `IREF-OTA-001`〜`004` | 同上（ダウンロードの開始の行） |
| 3 | `IREF-OTA-001`〜`004` | RX72N・RX671 は、判定条件によっては close の行がなくても合格する。署名が合わない image の拒否は、`IREF-OTA-013`・`014` で確認する |
| 4 | `IREF-OTA-001`〜`004` | 同上（activate の行） |
| 5 | `IREF-OTA-001`〜`004` | RX72N・RX65N は boot loader の行を見ず、新しい版で起動した事で代える。署名が合わない image の拒否は、`IREF-OTA-013`・`014` で確認する |
| 6 | `IREF-OTA-001`〜`004` | — |
| 7 | `IREF-OTA-001`〜`004` | 同じ版と古い版の拒否は、決まり 3・5 として `IREF-OTA-013`・`014` で確認する |
| 8 | `IREF-OTA-001`〜`004`・`013`・`014` | `001`〜`004` は、失敗の行が出ない事だけを見る。`013`・`014` は、署名の失敗の行が出る事を見る。ほかの失敗を起こす試験は無い。RX65N では、再試行の対象の `Cellular init failed`・`Cellular Open Failed` は不合格に数えない（[O2](../test-specification.md#o2-rx65n-の-ota)） |
| 9 | `IREF-OTA-001`〜`004` の RX671 | — |
| 10 | `IREF-OTA-001`〜`004` | 更新を受け入れた後の heap |
| 11 | `IREF-OTA-001`〜`004` の RX72N・RX671 | 合否の閾値は試験仕様にある |
| 12 | `IREF-OTA-001`〜`004` | 行は見ず、更新の後に新しい版が受け入れられた事で代える。消去の失敗は実機では起こさず、単体試験 [`test_rxci_ota_commit.py`](../../tools/ci/test_rxci_ota_commit.py) で確認する |
| 13 | `IREF-OTA-015` | — |
| 14 | `IREF-OTA-015` | boot loader が動かしたウォッチドッグによる再起動を見る。ほかの試験は、`Restarted by the watchdog.` が出ると不合格にする |

## 5. 確かめていない事

- 更新を試している途中に電源が切れる場合は、実機では確かめていません（boot loader の単体試験で確かめています）。
- 元の版の消去に失敗する場合は、実機では確かめていません（単体試験で確かめています）。
- 決まり 11 の RX671 の閾値（`minnbuf` 4 以上、`whdmax` 8 未満など）の根拠は、この repo の文書にありません。
