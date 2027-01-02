# 試験仕様

**▶ 試験結果を見る: https://oss.pages.gitlab.saffti.jp/import/github/renesas/iot-reference-rx/**

[[_TOC_]]

この repo の CI は、3 種類の基板（RX72N・RX65N・RX671）に実際にファームウェアを書き込み、AWS IoT Core へつないで 48 件の試験（16 項目 × 3 基板）を行います。この文書は、16 項目のテスト番号と、基板ごとの内容、期待値、対象外、確かめる試験と、合否の基準を定めます。運用（pipeline を起動する時に指定する変数、失敗した時に見る file）は [CI/CD 運用](details/ci-pipeline.md)にあります。

- 試験は、機能 3 種（MQTT・OTA・Fleet Provisioning）× TLS の実装 2 種（software・TSIP）× TLS の版 2 種（1.2・1.3）の 12 項目と、OTA で不正な更新を拒否する 2 項目、正しく動かない新しい版から元の版に戻る 1 項目、通信路の切断から接続し直す 1 項目を、3 種の基板で実行します。合わせて 48 件です。機能の決め方は[機能仕様書](architecture.md#2-機能と実装仕様書)にあります。
- テスト番号は `IREF-MQTT-001` の形です。一覧は[テスト項目の一覧](#テスト項目の一覧)にあります。
- どの要求をどの試験で確認しているか、試験の無い項目はどれかは、[要求と確認項目](#要求と確認項目)にあります。
- 合否は、基板の UART に出るログの行で決めます。AWS 側の状態（OTA の job の状態、thing の登録内容）は、合否に使いません。AWS 側では試験用の資源を作成し、試験終了時に削除するだけです。
- 毎晩の結果は[試験結果のページ](https://oss.pages.gitlab.saffti.jp/import/github/renesas/iot-reference-rx/)にあります。どの要求に試験があるかも、このページで確認できます。

| 基板・backend | TLS 1.2 | TLS 1.3 |
|---|---|---|
| RX72N（Ethernet）・software | MQTT・OTA・Fleet | MQTT・OTA・Fleet |
| RX72N・TSIP | MQTT・OTA・Fleet | MQTT・OTA・Fleet |
| RX65N（Cellular）・software | MQTT・OTA・Fleet | MQTT・OTA・Fleet |
| RX65N・TSIP | MQTT・OTA・Fleet | MQTT・OTA・Fleet |
| RX671（Wi-Fi）・software | MQTT・OTA・Fleet | MQTT・OTA・Fleet |
| RX671・TSIP | MQTT・OTA・Fleet | MQTT・OTA・Fleet |

以降は基本的にAI向けの網羅的資料です。人間が読む必要はありません。
内容を確認したい場合は、最初にAIへ要約を依頼してください。

---

## 位置づけ

- 試験項目は、[機能仕様書](architecture.md)の要求と、機能ごとの実装仕様書（[MQTT](details/mqtt.md)・[OTA](details/ota.md)・[Fleet Provisioning](details/fleet-provisioning.md)）の決まりから導きます。決まりごとに、どのテスト番号で確かめるか、試験対象外の項目は何かを、各実装仕様書の「決まりと試験の対応」に書きます。
- 対象は、`tools/ci/tests.json` の `ready` に載る 48 件です。1 件は、`tools/ci/rxci.py` の `test` が行う 1 回の流れ（書き込み・設定・観測・後処理）で、GitLab の pipeline では、名前が同じ 1 つの job です。
- 流れを定めるのは [`tools/ci/rxci_board.py`](../tools/ci/rxci_board.py) の `RECIPES`（基板 × 試験の種類の 12 通り）です。観測して合否を決めるプログラムは、`RECIPES` が起動する別の試験スクリプトです。
- 子 pipeline の `check` job は、CI のスクリプト自体と、CI が起動するスクリプトの単体試験（`tools/ci/test_rxci*.py` と、`rxci.py` の `CHECK_TESTS` に書いた `tools/ci/tests/` の試験）です。基板も AWS も使わず、この 42 件には数えません。
- この repo のコンポーネントコードは `IREF` です。この repo の試験仕様書は、この文書 1 つです。
- 通信性能のベンチマークは、この repo の試験ではありません。`PROFILE=full` の時に、この repo の子パイプラインでベンチマークをビルドして測ります。参照する project と測定項目は [CI/CD 運用のベンチマークの節](details/ci-pipeline.md#ベンチマークの-project)にあり、各 project の測り方と合否はその project の文書にあります。測る条件（回線・通信・向き・同時の本数）の一覧と、まだ測っていない条件は、[通信性能のベンチマークの条件の一覧](#通信性能のベンチマークの条件の一覧)にあります。

### ソフトウェアスタックと責任の区分

```mermaid
flowchart TB
    APP["アプリと移植層・CI のスクリプト<br/>Projects/・Common/・Demos/・tools/<br/>この repo"]:::own
    FORK["修正して OSS の repo に固定した部品<br/>r_cellular・rx_bootloader・mbedtls_with_TSIP<br/>r_sdio_rx・rm_littlefs_rx・rm_rtos_abstraction_rx<br/>wifi-host-driver・coreMQTT-Agent と Jobs の互換差分"]:::oss
    UP["上流の OSS をそのまま使う部品<br/>FreeRTOS の kernel と各 library・Mbed TLS<br/>AWS IoT の各 library・littlefs・tinycbor・tinycrypt"]:::black
    VEND["ベンダの部品<br/>rx-driver-package の BSP と FIT・TSIP のドライバ<br/>Type 1YN の firmware・BG96 の firmware"]:::black
    HW["MCU（RX72N・RX65N・RX671）と通信モジュール"]:::black
    APP ~~~ FORK ~~~ UP ~~~ VEND ~~~ HW
    classDef own fill:#e6f5df,stroke:#316b38,color:#111;
    classDef oss fill:#e4daf2,stroke:#593a82,color:#111;
    classDef black fill:#c9cdd0,stroke:#4c5359,color:#111;
```

| 色 | 区分 | 部品 | 個別の試験 | 問題が出たときの最初の動き |
|---|---|---|---|---|
| 緑 | 自社開発 | この repo のアプリ、移植層、CI のスクリプト | この文書の 16 項目（48 件）。CI のスクリプトは単体試験 | 自分たちで調べる |
| 紫 | OSS・中を確かめた | 修正して OSS の repo に固定した部品 | `r_cellular` には専用の試験リポジトリがある。ほかは、この文書の 16 項目（48 件）で結合して確かめる | 自分たちで中を調べる |
| 灰 | ブラックボックス | 上流の OSS をそのまま使う部品、ベンダの部品、MCU と通信モジュール | 持たない。この文書の 16 項目（48 件）で結合して確かめる | 上流またはベンダに問い合わせる |

部品の一覧は [`.gitmodules`](../.gitmodules) と、[機能仕様書のコードの地図](architecture.md#8-コードの地図c4-の-4-段目)にあります。

### RX72N Envision Kit のブートローダの版

RX72N Envision Kit の HardwareDebug をクリーンビルドし、生成した `boot_version.h` と起動ログの `Bootloader:` を照合する。共通コードと使う側のコミットがそれぞれの先頭 12 桁に一致し、日時の末尾が UTC を表す `Z` であることを確かめる。

## テスト番号の体系

- テスト番号は `IREF-<仕様書キー>-<連番 3 桁>` です。同じ試験は 3 基板で同じ番号です。1 基板ごとの結果は、`IREF-MQTT-001@RX671` のように、後ろに基板の名前を付けて表します。仕様書キーは `MQTT`・`OTA`・`FLEET` で、実装仕様書 1 つに 1 つです。決め方は[機能仕様書のテスト番号の体系](architecture.md#23-テスト番号の体系)にあります。
- 番号は [`tools/ci/tests.json`](../tools/ci/tests.json) の `ids` に書いて固定しています。`python3 tools/ci/rxci.py list` で、番号と名前の対応を表示できます。
- 名前は `<基板>:<backend>:<tls>:<feature>` です（例: `rx72n:sw:tls12:mqtt`）。`<backend>` は `sw`（Mbed TLS）と `tsip`（TSIP）です。CI の job の名前は、この名前です。
- pipeline で試験を選ぶ変数は、[CI/CD 運用](details/ci-pipeline.md#pipeline-を手動で起動する時の変数)にあります。

| 仕様書キー | 大分類 | 中分類 | 件数（構成 × 基板） | 実装仕様書 |
|---|---|---|---:|---|
| `MQTT` | `FUNC` | `OP` | 4 × 3 | [details/mqtt.md](details/mqtt.md) |
| `OTA` | `FUNC` | `OP`・`LIMIT` | 6 × 3 | [details/ota.md](details/ota.md) |
| `FLEET` | `FUNC` | `OP` | 4 × 3 | [details/fleet-provisioning.md](details/fleet-provisioning.md) |

上の分類は、試験の流れの分類です。どの試験も、AWS IoT Core を相手にした操作（`FUNC`・`OP`）です。1 つの試験は、安全の制約や非機能要件の確認も一緒に行います。確認することごとの分類は、次の節にあります。

## 要求と確認項目

[機能仕様書の要求](architecture.md#1-要求の一覧)ごとに、確認項目を決めています。確認項目の番号は `REQ-10-2` の形です。

表の基板の列は「試験がある構成 / 必要な構成」です。構成は、TLS の実装 2 種（software・TSIP）× 版 2 種（1.2・1.3）の 4 つです。

<!-- coverage:summary:begin -->

| 分類 | 全構成で確認 | 一部の構成だけ | 部品の試験 | 試験なし | 対象外 |
|---|---:|---:|---:|---:|---:|
| 機能: 操作と結果 | 15 | 0 | 0 | 0 | 0 |
| 機能: 表示 | 1 | 0 | 0 | 1 | 0 |
| 機能: 安全の制約 | 11 | 1 | 1 | 1 | 0 |
| 非機能: 内部処理 | 5 | 0 | 0 | 2 | 1 |
| 非機能: 診断 | 3 | 0 | 0 | 0 | 2 |
| 非機能: 性能と信頼性 | 6 | 0 | 1 | 2 | 0 |
| 合計 | 41 | 1 | 2 | 6 | 3 |

<!-- coverage:summary:end -->

<!-- coverage:checks:begin -->

| 番号 | 確認項目 | RX72N | RX65N | RX671 | 状況 | 補足 |
|---|---|---|---|---|---|---|
| `REQ-01-1` | Ethernet で通信できる状態にする | 4 / 4 | – | – | ✓ 全構成で確認 |  |
| `REQ-02-1` | 携帯網で通信できる状態にする | – | 4 / 4 | – | ✓ 全構成で確認 | 通信路の行は見ず、MQTT の行で判定する |
| `REQ-03-1` | Wi-Fi で通信できる状態にする | – | – | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-04-1` | MQTT で接続する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-04-2` | topic を購読する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-04-3` | publish する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-04-4` | 届いた publish を受け取る | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-05-1` | 更新の指示を受け取る | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-05-2` | ファームウェアを受信して書き込む | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-05-3` | 新しい版で起動する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-05-4` | 更新を確定する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-06-1` | 申請用の証明書で接続する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-06-2` | 新しい証明書と thing の名前を受け取る | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 | AWS に登録された内容は見ない |
| `REQ-06-3` | 受け取った証明書で接続し直す | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-12-1` | 設定した値で AWS IoT Core に接続する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-34-1` | ファームウェアの版を UART に出力する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-34-2` | 起動の状況を液晶に表示する | 0 / 1 | – | – | ✕ 試験なし | 液晶があるのは RX72N だけ。試験の追加: [#315](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/315) |
| `REQ-09-1` | 要求した版で接続する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-09-2` | ほかの版での接続を拒否する | 0 / 4 | 0 / 4 | 0 / 4 | ✕ 試験なし | 試験の追加: [#312](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/312) |
| `REQ-10-1` | 正しい署名のファームウェアを起動する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 | RX72N と RX65N は、新しい版で起動したことで確認する |
| `REQ-10-2` | OTA で受信した、不正な署名のファームウェアを拒否する | 2 / 2 | 2 / 2 | 2 / 2 | ✓ 全構成で確認 | 署名の検証は TLS の版に関係しないので、software と TSIP の 1 構成ずつで確認する |
| `REQ-10-3` | 不正な署名のファームウェアを、ブートローダが起動しない | – | – | – | ◇ 部品の試験 | 部品の試験: `RXBL-RSU-002`、`RXBL-HIL-002` |
| `REQ-27-1` | 同じ版を拒否する | 2 / 2 | 2 / 2 | 2 / 2 | ✓ 全構成で確認 |  |
| `REQ-27-2` | 古い版を拒否する | 2 / 2 | 2 / 2 | 2 / 2 | ✓ 全構成で確認 |  |
| `REQ-28-1` | 起動しない版から、元の版に戻る | 1 / 1 | 1 / 1 | 1 / 1 | ✓ 全構成で確認 | 戻る処理は TLS に関係しないので、1 構成で確認する |
| `REQ-28-2` | AWS IoT Core に接続できない版から、元の版に戻る | 1 / 1 | 1 / 1 | 1 / 1 | ✓ 全構成で確認 | 戻る処理は TLS に関係しないので、1 構成で確認する |
| `REQ-29-1` | ホスト名が違うサーバへの接続を中止する | 4 / 4 | 2 / 4 | 4 / 4 | △ 一部の構成だけ | RX65N の TLS 1.3 は、携帯網から試験用のサーバに届かないので確認できない。試験の追加: [#312](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/312) |
| `REQ-29-2` | ルート CA が違うサーバへの接続を中止する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-13-1` | Fleet Provisioning のログに出さない | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 | 試験スクリプトが検出できる形式だけを見る |
| `REQ-13-2` | MQTT と OTA のログに出さない | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 | 秘密鍵・パスワード・トークンを見る。証明書は見ない |
| `REQ-14-1` | TSIP 用に包んだ鍵だけを基板に送り、その鍵で接続する | 2 / 2 | 2 / 2 | 2 / 2 | ✓ 全構成で確認 | 試験スクリプトが平文の鍵を送らないことで確認する |
| `REQ-07-1` | ソフトウェアの TLS で接続する | 2 / 2 | 2 / 2 | 2 / 2 | ✓ 全構成で確認 |  |
| `REQ-08-1` | TSIP の TLS で接続する | 2 / 2 | 2 / 2 | 2 / 2 | ✓ 全構成で確認 |  |
| `REQ-11-1` | 使っていない面に書き込み、切り替えて起動する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-15-1` | `r_cellular` で通信する | – | 4 / 4 | – | ✓ 全構成で確認 | ドライバ単体の試験は、参照する部品の試験で行う |
| `REQ-16-1` | 固定した版の部品で動作する | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 |  |
| `REQ-25-1` | 無効にして接続する | 0 / 2 | 0 / 2 | 0 / 2 | ✕ 試験なし | 試験の追加: [#315](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/315) |
| `REQ-17-1` | 再開した接続と、0-RTT のデータの受理を確認する | – | – | – | – 対象外 | AWS IoT Core はセッションチケットを発行しないので、この repo の CI では確認できない |
| `REQ-30-1` | チェックサムが違うパケットを破棄する | 0 / 4 | 0 / 4 | 0 / 4 | ✕ 試験なし | RX72N は検査していない。試験の追加: [#315](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/315) |
| `REQ-21-1` | ログを判定するスクリプトが、合格と不合格を正しく分ける | – | – | – | ✓ 全構成で確認 |  |
| `REQ-22-1` | 試験の選択と pipeline の作成が正しい | – | – | – | ✓ 全構成で確認 |  |
| `REQ-23-1` | 排他制御と削除の処理が正しい | – | – | – | ✓ 全構成で確認 |  |
| `REQ-24-1` | IDT の試験に合格する | – | – | – | – 対象外 | IDT の最新版が、使っている FreeRTOS の版に対応していない。同じ観点の試験を、この表の項目として CI に追加する |
| `REQ-26-1` | 負荷を記録できる | – | – | – | – 対象外 | 開発者が手元で使う測定の機能で、製品の動作に関わらない |
| `REQ-18-1` | TCP・TLS 1.2・TLS 1.3 の送信と受信の速度を測定する | 1 / 1 | 1 / 1 | 1 / 1 | ✓ 全構成で確認 | 合格の下限値は、RX671 の TSIP の 1 接続だけにある |
| `REQ-19-1` | 受信と更新の確定までの時間を記録する | 1 / 1 | 1 / 1 | 1 / 1 | ✓ 全構成で確認 | 合格の基準は無い |
| `REQ-20-1` | heap と通信用のバッファの余裕が、基準の値以上である | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 | RX65N は FreeRTOS+TCP を使わないので、heap だけを見る |
| `REQ-31-1` | 通信路の切断から回復する | 1 / 1 | 1 / 1 | 1 / 1 | ✓ 全構成で確認 | RX72N は Ethernet のリンク、RX671 はアクセスポイントとの接続、RX65N は携帯網への接続を切る |
| `REQ-31-2` | サーバからの切断の後に、間隔を延ばしながら接続し直す | 4 / 4 | 4 / 4 | 4 / 4 | ✓ 全構成で確認 | AWS IoT 側で、基板の証明書を一時的に無効にする |
| `REQ-31-3` | DHCP サーバの応答が無い状態から回復する | 1 / 1 | – | 1 / 1 | ✓ 全構成で確認 | サーバの停止は、試験用のファームウェアが応答を無視することで再現する |
| `REQ-32-1` | 設定の保存中の電源断から起動する | 0 / 4 | 0 / 4 | 0 / 4 | ✕ 試験なし | 試験の追加: [#314](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/314) |
| `REQ-32-2` | ファームウェアの更新中の電源断から起動する | – | – | – | ◇ 部品の試験 | 部品の試験: `RXBL-HIL-004`。試験の追加: [#314](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/314) |
| `REQ-33-1` | 接続と送受信を長時間続ける | 0 / 4 | 0 / 4 | 0 / 4 | ✕ 試験なし | 今の試験は最長 25 分。試験の追加: [#314](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/314) |

<!-- coverage:checks:end -->

### 参照する部品の試験

サブモジュールとして使い、自分たちで修正している部品です。

<!-- coverage:parts:begin -->

| 部品 | 役割 | 試験仕様 | 試験結果 |
|---|---|---|---|
| [rx_bootloader](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/bootloader/submodule) | 署名の検証と、面の切り替え | [試験仕様](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/bootloader/submodule/-/blob/main/docs/test-specification.md) | [試験結果](https://submodule-396a72.pages.gitlab.saffti.jp/) |
| [r_cellular](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/r_cellular/r_cellular) | RX65N の Cellular のドライバ | [試験仕様](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/r_cellular/test/-/blob/main/docs/test-specification.md) | [試験結果](https://test-946fbf.pages.gitlab.saffti.jp/) |
| [r_flash_rx](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/r_flash_rx/r_flash_rx) | フラッシュメモリのドライバ | なし | なし |
| [rm_littlefs_rx](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/rm_littlefs_rx/rm_littlefs_rx) | 設定を保存するファイルシステム | なし | なし |
| [rm_rtos_abstraction_rx](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/rm_rtos_abstraction_rx/rm_rtos_abstraction_rx) | FreeRTOS の機能を呼び出す共通の層 | なし | なし |
| [r_sdio_rx](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/r_sdio_rx/r_sdio_rx) | RX671 の Wi-Fi モジュールとの通信のドライバ | なし | なし |
| [wifi-host-driver](https://gitlab.saffti.jp/oss/import/github/infineon/wifi-host-driver) | RX671 の Wi-Fi のドライバ | なし | なし |
| [FreeRTOS-Plus-TCP](https://gitlab.saffti.jp/oss/import/github/freertos/FreeRTOS-Plus-TCP) | TCP/IP の通信 | なし | なし |
| [mbedtls](https://gitlab.saffti.jp/oss/import/github/mbed-tls/mbedtls) | TLS と暗号（TSIP に対応した版を含む） | なし | なし |
| [r_simple_graphic_rx](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/r_simple_graphic_rx/r_simple_graphic_rx) | RX72N の液晶の描画 | なし | なし |
| [r_simple_glcdc_config_rx](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/r_simple_glcdc_config_rx/r_simple_glcdc_config_rx) | RX72N の液晶の設定 | なし | なし |

<!-- coverage:parts:end -->

### 表の直し方

表の正本は [test-coverage.json](test-coverage.json) です。要求・確認項目・試験のどれかを変えたら、このファイルを直し、次のコマンドで 2 つの文書の表を作り直します。

```bash
git submodule update --init --checkout tools/qc-evidence
python3 tools/ci/rxci.py coverage --write
```

CI の `check` job は、次のどれかがあると失敗します。

- 試験も、試験を追加する Issue も、対象外の理由も無い確認項目
- どの確認項目にも使われていない試験
- `test-coverage.json` と合わない表

## テスト項目の一覧

16 項目を 3 基板で実行し、合わせて 48 件です。すべて実装済み（`ready`）で、状態は「正式」です。大分類は `FUNC` です。中分類は、`IREF-OTA-013`〜`015` が `LIMIT`（安全の制約）、ほかは `OP` です。

### 構成とテスト番号

番号は、TLS の実装と TLS の版の組み合わせで決まります。CI の job の名前は `<基板>:<構成>:<種類>` です（例: `rx671:tsip:tls13:mqtt`）。

| 構成 | 名前 | MQTT（`mqtt`） | OTA（`ota`） | Fleet Provisioning（`fleet`） |
|---|---|---|---|---|
| software・TLS 1.2 | `sw:tls12` | `IREF-MQTT-001` | `IREF-OTA-001` | `IREF-FLEET-001` |
| software・TLS 1.3 | `sw:tls13` | `IREF-MQTT-002` | `IREF-OTA-002` | `IREF-FLEET-002` |
| TSIP・TLS 1.2 | `tsip:tls12` | `IREF-MQTT-003` | `IREF-OTA-003` | `IREF-FLEET-003` |
| TSIP・TLS 1.3 | `tsip:tls13` | `IREF-MQTT-004` | `IREF-OTA-004` | `IREF-FLEET-004` |

署名の不正な更新と、同じ版・古い版の更新を拒否する試験（`ota-reject`）は、`sw:tls12` が `IREF-OTA-013`、`tsip:tls13` が `IREF-OTA-014` です。署名と版の確認は TLS の版に関係しないので、software と TSIP の 1 構成ずつで行います。

正しく動かない新しい版から元の版に戻る試験（`ota-rollback`）は、`sw:tls12` の `IREF-OTA-015` です。戻る処理は TLS の実装と版に関係しないので、1 構成で行います。

通信路の切断から接続し直す試験（`reconnect`）は、`sw:tls12` の `IREF-MQTT-005` です。3 基板にあります。

`smoke` では、`IREF-MQTT-001` を 3 基板で実行します。

### 基板ごとの内容と期待値

どの試験でも、出力された TLS の版の行がすべて、その構成の版であることを確認します。期待値の詳しい行の文字列は、[合否の基準](#合否の基準)の各節にあります。「流れ」は [`tools/ci/rxci_board.py`](../tools/ci/rxci_board.py) の関数の名前です。

| テスト番号 | 基板 | 項目 | 期待値 | 対象外 | 流れ |
|---|---|---|---|---|---|
| `IREF-MQTT-001`〜`004` | RX72N | Ethernet から AWS IoT Core へ接続し、topic を購読して publish し、届いた publish を受け取る | 4 つの行（IP Address・購読・publish・受信）がそろう。その後、サーバからの切断から回復し、最後に、本物と確認できないサーバへの接続を中止する（[M1](#m1-rx72n-の-mqtt)・[M6](#m6-サーバからの切断からの回復)・[M4](#m4-本物と確認できないサーバへの接続の中止)） | エラーの行 | `mqtt_rx72n` |
| `IREF-MQTT-001`〜`004` | RX65N | Cellular（BG96）から AWS IoT Core へ接続し、topic を購読して publish し、届いた publish を受け取る | 購読・publish・受信の行がある。その後、サーバからの切断から回復し、最後に、本物と確認できないサーバへの接続を中止する（[M2](#m2-rx65n-の-mqtt)・[M6](#m6-サーバからの切断からの回復)・[M4](#m4-本物と確認できないサーバへの接続の中止)） | — | `mqtt_rx65n` |
| `IREF-MQTT-001`〜`004` | RX671 | Wi-Fi（Type 1YN）から AWS IoT Core へ接続し、topic を購読して publish し、届いた publish を受け取る | Wi-Fi の join、network、MQTT の接続、購読・publish・受信の行がそろう。その後、サーバからの切断から回復し、最後に、本物と確認できないサーバへの接続を中止する（[M3](#m3-rx671-の-mqtt)・[M6](#m6-サーバからの切断からの回復)・[M4](#m4-本物と確認できないサーバへの接続の中止)） | — | `mqtt_rx671` |
| `IREF-MQTT-005` | 全基板 | 通信路（Ethernet のリンク、Wi-Fi のアクセスポイントとの接続、携帯網への接続）が切れて戻った後に、AWS IoT Core に接続し直して、送受信する。これを 4 回繰り返し、4 回目は短い切断にする。RX72N と RX671 では、DHCP サーバの応答が無い状態からの回復も、起動の時とリースの更新の時に確認する。RX671 と RX65N では、接続先が無い起動からの回復も確認する | 切断と DHCP の停止の後のそれぞれで、送ったメッセージが戻る（[M5](#m5-通信路の切断からの回復)） | 本物のルーターの停止と圏外 | `mqtt_rx72n`・`mqtt_rx671`・`mqtt_rx65n` |
| `IREF-OTA-001`〜`004` | RX72N | Ethernet から AWS IoT の OTA で新しい版を受け取り、その版で起動する | OTA の判定（共通）の 4 つの証明のどれかが成り立ち、更新後の版 0.9.3 で起動する（[O1](#o1-rx72n-の-ota)） | AWS 側の job の状態 | `ota_rx72n` |
| `IREF-OTA-001`〜`004` | RX65N | Cellular（BG96）から AWS IoT の OTA で新しい版を受け取り、その版で起動する | 5 つの印と受理の印があり、更新後の版 0.9.99 で起動し、O2 に挙げた致命のエラー文字列が無い（再試行の対象の `Cellular init failed`・`Cellular Open Failed` は除く）（[O2](#o2-rx65n-の-ota)） | AWS 側の job の状態。更新後の資源の余裕 | `ota_rx65n` |
| `IREF-OTA-001`〜`004` | RX671 | Wi-Fi（Type 1YN）から AWS IoT の OTA で新しい版を受け取り、その版で起動する | boot loader の印、OTA の判定（共通）と完了の印、更新前後の handshake、更新後の資源の余裕の閾値を満たし、版 0.1.1 で起動する（[O3](#o3-rx671-の-ota)） | AWS 側の job の状態 | `ota_rx671` |
| `IREF-OTA-013`・`014` | RX72N・RX65N・RX671 | 署名の無い更新、登録していない鍵で署名した更新、同じ版の更新、古い版の更新を拒否し、元の版で動き続ける | 4 つの更新の失敗を UART と AWS に出力し、元の版だけが起動する（[O4](#o4-不正な更新の拒否)） | — | `ota_rx72n`・`ota_rx65n`・`ota_rx671` |
| `IREF-OTA-015` | RX72N・RX65N・RX671 | 正しい署名で番号も新しいが、起動しない版と、サーバを検証できない版に更新した後、元の版に戻る | どちらの更新でも、元の版が起動し、更新の失敗を UART と AWS に出力する（[O5](#o5-正しく動かない新しい版からの復帰)） | — | `ota_rx72n`・`ota_rx65n`・`ota_rx671` |
| `IREF-FLEET-001`〜`004` | RX72N | Ethernet から Fleet Provisioning を行い、証明書と thing の名前を受け取り、その証明書で接続し直す | 5 つの印がそろい、機密の payload が UART に出ない（[F1](#f1-rx72n-の-fleet-provisioning)） | AWS 側に作られた thing と証明書の中身。template の異常などの異常系 | `fleet_rx72n` |
| `IREF-FLEET-001`〜`004` | RX65N | Cellular（BG96）から Fleet Provisioning を行い、証明書と thing の名前を受け取り、その証明書で接続し直す | 5 つの印がそろい、機密の payload が UART に出ない（[F2](#f2-rx65n-の-fleet-provisioning)） | AWS 側に作られた thing と証明書の中身。template の異常などの異常系 | `fleet_rx65n` |
| `IREF-FLEET-001`〜`004` | RX671 | Wi-Fi（Type 1YN）から Fleet Provisioning を行い、証明書と thing の名前を受け取り、その証明書で接続し直す | 5 つの印がそろい、機密の payload が UART に出ない。handshake の行が 2 件以上（[F3](#f3-rx671-の-fleet-provisioning)） | AWS 側に作られた thing と証明書の中身。template の異常などの異常系 | `fleet_rx671` |

### 旧番号との対応

2026-12 までは、基板ごとに別の番号でした。1.6.0 までのリリースの記録は旧番号です。試験結果のページは、2026-12 までの定期実行の結果を今の番号に読み替えて表示します。

| 旧番号 | 今の番号 |
|---|---|
| `IREF-MQTT-001`〜`004`、`IREF-OTA-001`〜`004`、`IREF-FLEET-001`〜`004` | 同じ番号の RX72N |
| `IREF-MQTT-005`〜`008`、`IREF-OTA-005`〜`008`、`IREF-FLEET-005`〜`008` | `001`〜`004` の RX65N |
| `IREF-MQTT-009`〜`012`、`IREF-OTA-009`〜`012`、`IREF-FLEET-009`〜`012` | `001`〜`004` の RX671 |
| `BENCH-01`〜`12` | 同じ番号の RX72N |
| `BENCH-13`〜`24` | `BENCH-01`〜`12` の RX65N |
| `BENCH-25`〜`36` | `BENCH-01`〜`12` の RX671 |

## 合否の基準

### 認証情報の検査（全試験で共通）

試験の最後に、保存するすべてのログを調べます（[`tools/ci/rxci_secrets.py`](../tools/ci/rxci_secrets.py)）。秘密鍵の PEM か、その試験で使った秘密鍵・パスワード・トークンの値があれば、不合格にします。見つけたファイルは、中身を消して保存します。ログに出すのは、ファイルの名前と CI 変数の名前だけです。

### 全試験に共通

- 1 試験は 1 つの process です。基板の lock を取り、全消去、書き込み、設定、観測の順に実行し、最後に後処理を行います。`rxci_board.py` の `run_test` が、`junit.xml` に 1 件の testcase を書きます。
- 合格は、流れの step がすべて成功して終わる事です。書き込み・設定・観測のどれか 1 つの step が、0 以外の終了 code で終わるか、上限の時間を超えると不合格です。観測の step だけでなく、書き込みと設定の step の失敗も、不合格に数えます。
- 合否の中心は観測の step です。観測のスクリプトは、基板の UART を読み、ログの行に決まった文字列があるかを見て、合格なら終了 code 0 を返します。
- 後処理の step が `RuntimeError` で失敗した時も不合格です（OTA の資源の削除、thing の削除）。
- RX72N 以外の基板は、試験の後にリセットのまま止めます。RX72N は、表示のため動かしたままです。
- 観測の step の制限時間は、試験スクリプトごとに異なります（下記の各節）。job 全体の上限は 90 分です（基板の lock の待ちが最長 50 分、試験そのものが 40 分）。

### TLS の版の見方

48 試験の全部が、名前の TLS の版で handshake した事を合否に使います。版は、試験の名前（`tls12`・`tls13`）から `rxci_board.py` の `require_tls` が作り（`TLSv1.2`・`TLSv1.3`）、観測のスクリプトに `--require-tls-version` で渡します。接続先も同じ版から決めます。TLS 1.2 は CI 変数 `AWS_IOT_ENDPOINT`、TLS 1.3 は `tests.json` の `endpoints` の値です。決め方は `rxci.py` の `endpoint` の 1 か所で、build（RX671 の app・Fleet を含む）と試験が同じ関数を使います。

共通の判定は、「UART のログに、handshake の版の行が 1 件以上あり、すべてが要求した版」です。要求した版と違う版の行が 1 件でもあれば不合格で、版の行が 1 件も無い場合も不合格です。版の行は、ファームウェアが出す `TLS handshake successful: version …` です。

| 試験の種類 | 版を見る行と条件 |
|---|---|
| RX72N の MQTT | handshake の行が 1 件以上あり、すべて要求した版（TLS 1.2・1.3 とも） |
| RX65N の MQTT | 成功を判定した時点までの handshake の行が 1 件以上あり、すべて要求した版 |
| RX671 の MQTT | 要求した版の handshake の行があり、ほかの版の行が無い |
| Fleet（RX72N・RX65N） | handshake の行が 1 件以上あり、すべて要求した版 |
| Fleet（RX671） | handshake の行が 2 件以上あり、すべて要求した版。2 件は申請用の接続と受け取った証明書での接続を想定した数で、行と接続の対応は見ない |
| OTA（RX72N・RX65N） | handshake の行が 1 件以上あり、すべて要求した版 |
| OTA（RX671） | すべて要求した版。更新前の基準のアプリと、更新後のアプリの両方で handshake の行がある |

- RX671 の software は、TLS の版ごとに build が分かれます。TSIP も分かれます。RX72N と RX65N の software は、1 つの build を両方の版に使い、接続先で版を分けます（[`rxci_build.py`](../tools/ci/rxci_build.py)）。RX671 の software の build は、TLS 1.2 と 1.3 の両方に対応するので、接続先に応じて版が決まります。この接続先を取り違えると、名前と違う版でつながります。そこで、版の判定を全試験に入れています。
- 1 本の試験の中で複数の接続を張る流れ（RX72N の複数の TLS 接続の demo、Fleet の 2 回の接続、OTA の再起動の前後）も、観測したすべての handshake の行が要求した版でなければ不合格です。行がどの接続のものかは、OTA（RX671）の更新の前後を除いて見ません。

### MQTT

#### M1 RX72N の MQTT

- 流れ: [`mqtt_rx72n`](../tools/ci/rxci_board.py)。全消去、署名者の公開鍵・boot loader・アプリの書き込み、UART の CLI で thing・接続先・証明書・秘密鍵の設定（TSIP は秘密鍵を送らず、包んだ鍵を別に送る）、リセット。
- 観測: [`tools/test_mqtt_rx72n.py`](../tools/test_mqtt_rx72n.py) が、リセットのあと最大 600 秒、UART を読みます。4 つの印がそろった時点で止めます。
- 合格: 次の 4 つの文字列が、UART のどこかの行にある。TLS の条件（[TLS の版の見方](#tls-の版の見方)）を満たす。
  - `IP Address:`
  - `Successfully subscribed to topic`
  - `Successfully sent QoS`
  - `Received incoming publish message Task `（自分が送った publish が AWS IoT から戻り、その中身を受け取った）
- 不合格: 4 つがそろわないまま制限時間に達する。boot loader が `jump to user program` を出したあと、45 秒たってもアプリの出力が無い。TLS の条件を満たさない（要求した版と違う版の handshake の行がある、または行が無い）。
- 続けて行う確認: 上の合格のあと、[M6](#m6-サーバからの切断からの回復)、[M4](#m4-本物と確認できないサーバへの接続の中止) の順に確認します。
- 見ない: `Failed to connect to MQTT broker`・`TLS connection failed` などのエラーの行は、表示するだけで、合否に使いません。

#### M2 RX65N の MQTT

- 流れ: [`mqtt_rx65n`](../tools/ci/rxci_board.py)。全消去と書き込みのあと、software は試験ごとの thing と証明書を AWS に作り、TSIP は基板に固定の thing と証明書を使います。Cellular 用の設定と証明書を専用の設定スクリプト（[`tools/bg96_bootloader_integration.py`](../tools/bg96_bootloader_integration.py)）で入れ、アプリを起動します。
- 観測: 同じ試験スクリプトの `verify-mqtt`（`--require-mqtt-pubsub`）が、アプリの起動の印を最大 420 秒、その後 MQTT の印を最大 900 秒待ちます。
- 合格: `Successfully subscribed to topic`・`Successfully sent QoS`・`Received incoming publish message Task ` の 3 つの行がある。さらに TLS の条件を満たす（この時点までに見た handshake の行が 1 件以上あり、すべて要求した版）。
- 不合格: アプリの起動の印が出ない。`Cellular init failed` が出る（アプリを最大 2 回リセットして再試行し、再試行の上限に達しても初期化に失敗すれば不合格）。MQTT の接続失敗（`failed to connect`・`MQTT Agent connect fail`・`MQTT connection failed`）が 3 回。1 回の接続で複数の行が出ても、1 回と数える。`AT+QISEND` の直後の `ERROR` が、回復の印なしに 30 回。時間切れ。この時点までの handshake の行に、要求した版と違う版がある、または行が無い。
- 続けて行う確認: 上の合格のあと、[M6](#m6-サーバからの切断からの回復)、[M4](#m4-本物と確認できないサーバへの接続の中止) の順に確認します。

#### M3 RX671 の MQTT

- 流れ: [`mqtt_rx671`](../tools/ci/rxci_board.py)。software・TSIP とも、専用の build を持ちません。OTA 用の成果物一式（provisioner・boot loader・基準のアプリ）を使います。全消去、provisioner で Wi-Fi・接続先・基板に固定の thing と証明書・鍵（TSIP は包んだ鍵）・署名者の公開鍵を設定、基準のアプリを UART で boot loader へ送ります。終わりに全消去します。
- 観測: [`tools/ci/test_rx671_wifi_uart.py`](../tools/ci/test_rx671_wifi_uart.py) の `--mode mqtt` が、リセットのあと最大 300 秒、UART を読みます。
- 合格: 次の 7 つの文字列がすべて出る。要求した版（TLS 1.2 の試験は `TLSv1.2`、TLS 1.3 は `TLSv1.3`）の `TLS handshake successful: version` の行も出る。
  - `whd_wifi_join=00000000`
  - `WHD bring-up done`
  - `FreeRTOS+TCP network up`
  - `Successfully connected to MQTT broker.`
  - `Successfully subscribed to topic`
  - `Successfully sent QoS`（QoS 1 なので、AWS IoT の受信の応答を受け取った後に出る）
  - `Received incoming publish message Task `
- 不合格: そろわないまま制限時間に達する。要求した版と違う版の handshake の行が 1 件でもある。`whd_wifi_join`・`whd_wifi_on` の値が 0 以外。Wi-Fi の起動で IOCTL の取り違え（`Received a response for a different IOCTL - retry`）が出て、ネットワークが利用可能になる前に失敗した時は、基板全体のリセットを 1 回だけ行って再試行する。
- 続けて行う確認: 上の合格のあと、[M6](#m6-サーバからの切断からの回復)、[M4](#m4-本物と確認できないサーバへの接続の中止) の順に確認します。

#### M4 本物と確認できないサーバへの接続の中止

3 基板の MQTT の試験の最後に行います。[`tools/test_tls_rejection.py`](../tools/test_tls_rejection.py) が、設定を 1 つ変えた基板をリセットし、UART を読みます。RX72N と RX65N は、アプリの CLI で設定を変えます。RX671 のアプリには CLI が無いので、確認ごとに全消去から始めて、provisioner で設定を入れ直し、基準のアプリを書き直します。制限時間は、RX72N と RX671 が最大 180 秒、RX65N が最大 420 秒です。

| 変える設定 | サーバ | 合格の行 |
|---|---|---|
| 接続先（TLS 1.2） | 同じ AWS IoT のサーバの IP アドレス。証明書に、その IP アドレスは無い | `Server certificate verify flags=0x00000004:` |
| 接続先（TLS 1.3） | 基板をつないだ Raspberry Pi の IP アドレス。Raspberry Pi が 8883 番の接続を Amazon S3 に中継する。S3 の証明書は、ルート CA が AWS IoT と同じで、名前が違う | 同上 |
| ルート CA | 元の AWS IoT のサーバ。ルート CA は、その場で作成した別の証明書 | `Failed to RootCA certificate verification` か `Server certificate verify flags=0x00000008:` |

- 不合格: `TLS handshake successful` が先に出る。制限時間に達する。
- RX72N と RX65N は、最後に、接続先とルート CA を元の設定に戻してリセットし、もう一度接続する。制限時間の間に `TLS handshake successful` が出れば合格。上の確認が不合格の時も、設定は元に戻す。RX671 は、試験の終わりに全消去するので、元に戻さない。
- RX65N の TLS 1.3 では、ルート CA だけを確認する。AWS IoT は名前を指定しない TLS 1.3 の接続を切断し、携帯網の RX65N は Raspberry Pi の中継に届かないため。

#### M5 通信路の切断からの回復

`<基板>:sw:tls12:reconnect` の判定です。

- 切断の方法: 試験用のファームウェア（`build rx72n/software/reconnect`、`build rx65n/software/reconnect`、`build rx671/software-tls12/reconnect`）が、通信路を切り、元に戻す。これを 4 回繰り返す。家のルーターは停止しない。

  | 基板 | 方法 | 1 回目 | 2 回目 | 3 回目 | 4 回目 |
  |---|---|---:|---:|---:|---:|
  | RX72N | Ethernet の PHY を Power Down にして、リンクを切る | 20 秒 | 20 秒 | 20 秒 | 3 秒 |
  | RX671 | 無線モジュールをアクセスポイントから切断し、存在しない SSID に接続させる | 20 秒 | 20 秒 | 90 秒 | 3 秒 |
  | RX65N | 通信モジュールの無線を停止し（`AT+CFUN=4`）、携帯網に接続させない | 20 秒 | 20 秒 | 20 秒 | 3 秒 |

  4 回目では、別の LAN へのケーブルの短時間の差し替えを想定する。RX671 の 3 回目では、ルーターの再起動を想定する。アプリは、切断を無線モジュールからの通知で知る。本物のアクセスポイントの停止では、モジュールが切断に気付くまでの時間がこれに加わる。
- RX65N では、切断をアプリに知らせるものが無い。MQTT agent は、keep-alive の応答が無いことで気付く。上の表の時間は、MQTT agent が切断に気付いてから数える。
- 接続先が無い起動: RX671 では、存在しない SSID で起動し、接続に失敗した後に元の SSID に戻す。RX65N では、携帯網に接続させずに起動し、約 10 秒後に接続できるようにする。
- 試験用の処理は `RXCI_RECONNECT` を定義した build だけに入り、製品の build には入らない。TLS の接続の行を数え間違えないように、この build では 2 つ目の TLS 接続の demo を起動しない。
- DHCP サーバの停止（RX72N・RX671）: 試験用のファームウェアが、DHCP の応答を無視することで、サーバが停止した状態を再現する。サーバも家のルーターも停止しない。無視するのは、起動から固定の IP アドレスを使い始めるまでと、4 回目の切断から回復した後である。リースの期間は、サーバの値に関係なく 120 秒とする。固定の IP アドレスは、試験の LAN に無い 192.0.2.114 にする。
- 観測: [`tools/test_mqtt_rx72n.py`](../tools/test_mqtt_rx72n.py) の `--reconnect` が、最大 1,500 秒、UART を読む。RX65N では `--cellular` も付け、IP アドレスと DHCP の行を見ない。
- 合格（RX72N・RX671）: 起動の後、固定の IP アドレスでネットワークを使い始め、DHCP サーバの応答が戻ると、再起動せずに DHCP の IP アドレスに切り替える。切り替えが名前解決の途中に重なると、MQTT agent は最初の接続をやり直す。このため、最初の接続に限り、TLS の接続が 2 回以上あってもよい。
- 合格: 最初の接続と、4 回の切断のそれぞれで、次の行が順に出る（`RX263` の行）。
  1. 通信路の切断、MQTT の切断、通信路の復帰（最初の接続には無い）
  2. DHCP での IP アドレスの取得、要求した版での TLS の接続、新しい MQTT の接続
  3. 購読のやり直しを AWS IoT が確認した後に、QoS 1 で送ったメッセージの PUBACK と、同じメッセージの受信。メッセージは、起動ごとの乱数と回数で見分ける
- 合格（RX72N・RX671）: DHCP サーバを停止した後も、リースの期限の 10 秒前に、同じ接続で送受信できる。期限が来ると切断し、DHCP サーバの応答が戻ると、接続し直して送受信する。
- 合格: 途中で基板が再起動しない。

#### M6 サーバからの切断からの回復

3 基板の MQTT の試験で、上の合格のあと、M4 の前に行います。ファームウェアと基板の設定は変えず、リセットもしません。

1. [`tools/test_server_disconnect.py`](../tools/test_server_disconnect.py) が、AWS IoT で基板の証明書を無効にする。新しい接続は断られるが、今の接続は切れない（実測で 10 分以上）。
2. この試験のために作成した別の thing の証明書で、基板と同じクライアント ID を使って接続する。AWS IoT は、同じ ID の古い接続である基板の接続を切る。
3. 基板が接続を試す間隔を UART で読む。間隔が延びたことを確認したら、証明書を有効に戻す。
4. 基板が接続し直すのを待つ。

- 合格: 次の両方を満たす。
  - 待ち時間（`Retrying connection in <待ち時間> ms`）が、どの回も上限（500、1,000、2,000、4,000、5,000、5,000 … ミリ秒）以内で、そのうち 1 回以上が 2,000 ミリ秒を超える。待ち時間は乱数なので、前の回より短いこともある。2,000 ミリ秒を超える値は、上限が延びた 4 回目以降にだけ出る。
  - 証明書を有効に戻した後に、`Successfully connected to MQTT broker` が出る。TLS の条件（[TLS の版の見方](#tls-の版の見方)）を満たす。
- 不合格: 3 と 4 のどちらかが 300 秒以内に終わらない。途中で基板が再起動する。
- 後処理: 証明書を有効に戻し、試験のために作成した thing と証明書を削除する。試験が途中で止まった時は、`after_script` が行う。

### Fleet Provisioning

3 基板とも、観測のスクリプトは [`tools/test_fleet_rx72n.py`](../tools/test_fleet_rx72n.py) です。基板が申請用の証明書（claim 証明書）で AWS IoT Core へつなぎ、新しい証明書と thing の名前を受け取り、その証明書でつなぎ直すまでを、UART の行で見ます。

合格は、次の 5 つの文字列がすべて出て、TLS の条件（[TLS の版の見方](#tls-の版の見方)）を満たし、機密の payload が UART に出ていない事です。

| 印の名前 | UART の文字列 |
|---|---|
| `claim_mqtt` | `Established connection with claim credentials.` |
| `certificate` | `Received certificate with Id:` |
| `thing_name` | `Received AWS IoT Thing name:` |
| `provisioned_mqtt` | `Sucessfully established connection with provisioned credentials.`（`Sucessfully` の綴りは、アプリのログの現物のまま） |
| `complete` | `Demo completed successfully.` |

- 不合格: 5 つがそろわないまま制限時間に達する。TLS の条件を満たさない。証明書の要求・証明書・秘密鍵・所有権の token（`certificateOwnershipToken`）が UART に出た（`Sensitive Fleet credential payload observed`）。`WHD startup failed`（RX671 の Wi-Fi の起動が失敗した値）と `Cellular init failed`・`Cellular Open Failed` は、観測を打ち切る。
- 再試行: AWS の資源ができる前（5 つの印も thing 名も証明書も出ていない）の起動の失敗だけ、アプリをリセットして再試行する。回数は RX65N と RX671 が 2、RX72N が 0。
- 見ない: 上の失敗の文字列以外のエラーの行（`Failed to establish MQTT session` など）は、5 つの印がそろえば合格とし、非致命の扱いにする。AWS 側に作られた thing と証明書の中身は見ない。
- 後処理: 基板が作った thing と証明書を、試験スクリプトが記録した名前で削除する。

#### F1 RX72N の Fleet Provisioning

- 流れ: [`fleet_rx72n`](../tools/ci/rxci_board.py)。Fleet 用の build を書き、UART の CLI で接続先・template・claim 証明書と鍵を設定、観測。TSIP でも包んだ鍵は送りません。
- 観測: 最大 600 秒。

#### F2 RX65N の Fleet Provisioning

- 流れ: [`fleet_rx65n`](../tools/ci/rxci_board.py)。Fleet 用の build を書き、Cellular 専用の設定スクリプトで claim 証明書を入れ、観測。
- 観測: 最大 900 秒。

#### F3 RX671 の Fleet Provisioning

- 流れ: [`fleet_rx671`](../tools/ci/rxci_board.py)。Wi-Fi と claim 証明書を build に入れたアプリ（暗号化して受け渡す）を書き、観測。終わりにアプリの領域を消去する。
- 観測: 最大 900 秒。handshake が 2 件以上（TLS 1.2・1.3 とも）。`fleet-junit.xml` も出す。

### OTA

3 基板とも、更新用のファームウェア（`tests.json` の `ota_candidate_version` の版）を署名して AWS に置き、OTA の更新（job）を作ります。基板は、まず通常のアプリ（基準）で起動し、job を受け取って新しい版へ更新し、再起動して新しい版で動きます。

#### OTA の後のメモリの余裕（共通）

3 基板とも、OTA の判定の後に、UART のログの新しい版の部分を [`tools/ci/rxci_ota_memory.py`](../tools/ci/rxci_ota_memory.py) が確認します。

- 合格: `Smallest free heap since the start: <B> bytes` の行があり、値が 16,384 以上。TLS の 1 レコードの最大の大きさ（2^14 バイト。RFC 8446 の 5.1 節）を、一番メモリを使った時にも確保できる値です。この行は、TLS の接続をした後、新しい版が更新を受け入れる直前に出ます。
- RX72N は、FreeRTOS+TCP の `Network buffers: <今の空き> lowest <最小の空き>` の行もあり、最小の空きが 1 以上（1 度も尽きていない）。
- 不合格: 行が無い。値が基準を下回る。

#### O1 RX72N の OTA

- 流れ: [`ota_rx72n`](../tools/ci/rxci_board.py)。名前に pipeline と job の番号を含む試験用の thing を作る。更新用のファームウェアを S3 へ置いて OTA の更新を作る。全消去と書き込み。UART の CLI で thing・接続先・証明書・コード署名の証明書を設定（TSIP は包んだ鍵も送る）。
- 観測: [`tools/test_ota.py`](../tools/test_ota.py) が、最大 900 秒、UART を読みます。期待する版は、更新用のファームウェアの版です。
- 合格: [OTA の判定（共通）](#ota-の判定共通)を満たす。
- 後処理: OTA の更新・job・ファイルと試験用の thing を削除する。削除に失敗すると不合格。

#### O2 RX65N の OTA

- 流れ: [`ota_rx65n`](../tools/ci/rxci_board.py)。software は試験ごとの thing と証明書を作る。TSIP は基板に固定の thing を元に、試験用の thing を作る。更新用のペイロードに、build で付けた署名を添えて OTA の更新を作る。全消去と書き込み、Cellular 用の設定、コード署名の証明書の格納。
- 観測: [`tools/bg96_ota_monitor.py`](../tools/bg96_ota_monitor.py) が、最大 900 秒、UART を読みます。観測の開始時に、`rfp-cli` でアプリをリセットする。`Activate Image event Received` か `OTA image is in selfcheck mode.` が出たあと 15 秒、UART 出力がなければ、アプリをもう 1 回リセットする。`Cellular init failed`・`Cellular Open Failed` が出たら、最大 2 回、アプリをリセットして観測をやり直す。
- 合格: 次をすべて満たす。
  - 次の 5 つの印がある: `Received OTA Job.`・`Starting The Download.`・`Downloaded block`・`Close file event Received`・`Activate Image event Received`
  - 受理の印のどれか 1 つがある: `New image has higher version than current image, accepted!`・`Accepted and committed final image.`・`---OTA Completed successfully!---`
  - `Application version` の行に、期待する版がある
  - 次のエラー文字列が出ていない（`Cellular init failed`・`Cellular Open Failed` は再試行の対象で、不合格に数えない）: `Failed to decode the image signature`・`Failed to parse the job document`・`Unable to create the OTA file`・`OTA job failed`・`No certificate stored in DF`・`signature verification failed`・`R_FWUP_VerifyImage returns error`・`The image version is invalid`・`OTA is failed`・`rollback`
  - TLS の条件を満たす
- 見ない: 印の順序は見ません（印が出たかだけを見る）。
- 後処理: OTA の更新・job・ファイルと試験用の thing を削除し、この job が作った thing（名前が `rxci-p<pipeline>-j<job>` で始まる）も削除する。

#### O3 RX671 の OTA

- 流れ: [`ota_rx671`](../tools/ci/rxci_board.py)。software は試験ごとの thing と証明書を作る。TSIP は基板に固定の thing を使う。試験用の thing は作成せず、固定の thing は削除しない。更新用のペイロードと署名で OTA の更新を作る。全消去のあと、provisioner で Wi-Fi・接続先・証明書・署名者の公開鍵を設定する（TSIP は包んだ鍵も）。認証情報は build に入れない。
- 観測: [`tools/test_rx671_ota.py`](../tools/test_rx671_ota.py) が、boot loader を起動し、基準のアプリ（RSU）を UART で送って書き、アプリの起動を待ち、OTA を最大 900 秒観測します。
- 合格: 次をすべて満たす。
  - boot loader の印がすべて出る: 署名者の公開鍵の読み込み（`Loading user code signer public key from LittleFS:`・`found.`）、`start installing user program.`、`send "userprog.rsu" via UART.`、`completed installing firmware.`、`integrity check scheme = sig-sha256-ecdsa`、`on code flash integrity check...OK`、`update LIFECYCLE_STATE`、`software reset...`、`jump to user program`、基準の版の `Application version`
  - アプリの起動の印 `RX671 OTA startup ready: WHD and DHCP lease verified` が出る（`RX671 OTA startup retry:` が出たら、基板全体のリセットを最大 2 回行う）
  - [OTA の判定（共通）](#ota-の判定共通)を満たす。さらに `OTA Completed successfully!` の印が要る
  - 更新を始める前（基準のアプリ）と、更新後のアプリの両方で、要求した版の TLS の handshake の行がある
  - 更新後に最初に出る `[RX671_OTA_CAPACITY]` の行が、`minheap` 16,384 B 以上、`minnbuf` 4 以上、`whdmax` 8 未満、`tempfail`・`permfail`・`waitloop` が 0
- 不合格: 上のどれかを満たさない。boot loader の `fatal error occurred.`・`not found; refusing to boot.`・`integrity check...NG`・`Code flash is completely broken.`・`RX671 OTA fatal:` が出る。
- 後処理: 全消去（data flash に Wi-Fi のパスフレーズと鍵が残るため）。OTA の更新・job・ファイルを削除し、この job が作った thing（名前が `rxci-p<pipeline>-j<job>` で始まる）も削除する。

#### O4. 不正な更新の拒否

3 基板で同じ判定です（`<基板>:sw:tls12:ota-reject`・`<基板>:tsip:tls13:ota-reject`）。設定は O1〜O3 と同じです。基板には、O1〜O3 で更新用に使う新しい版を最初から書き込みます。O1〜O3 で最初に書き込む版が、この試験では古い版になります。

- 更新: 次の 4 つを、この順に送る。

| 更新 | イメージの版 | 署名 | 拒否する理由 |
|---|---|---|---|
| 1 | 実行中と同じ | 無い | 署名が無い |
| 2 | 実行中と同じ | 試験のたびに作る鍵（基板に登録しない） | 署名が合わない |
| 3 | 実行中と同じ | 正しい | 同じ版 |
| 4 | 実行中より古い | 正しい | 古い版 |

- 観測: [`tools/test_ota_rejection.py`](../tools/test_ota_rejection.py) が、最大 1,500 秒、UART を読みます。RX671 では、アプリを書いた後に [`tools/test_rx671_ota.py`](../tools/test_rx671_ota.py) が同じ判定をします。
- 合格: 次の行が、この順序で出る。
  1. 実行中の版の `Application version`
  2. 更新 1: `Failed to parse the job document!` と `OTA is failed!`
  3. 更新 2〜4 のそれぞれ: `Received OTA Job.`・`Close file event Received`、アプリが拒否した理由、`OTA is failed!`、`RX secure boot program`・`integrity check...NG`（再起動と、ブートローダによる拒否）、実行中の版の `Application version`
  4. `No pending jobs.`（実行中の版での再接続）
- 合格: アプリが拒否した理由は、更新 2 が `signature verification failed`、更新 3 と 4 が `The received release <受け取った番号> is not newer than the running release <実行中の番号>` である。更新 3 では 2 つの番号が同じで、更新 4 では違う。
- 合格: `Activate Image event Received` と、実行中と違う版の起動が無い。更新 2 を拒否するまでに `signature verification passed` が無い。
- 合格: 更新 1 の拒否から更新 2 の `OTA is failed!` までの間に、再起動を示す `RX secure boot program` と `Application version` が無い。
- 合格: AWS IoT で、4 つの job の実行状態がどれも `FAILED` である。
- 合格: TLS の接続が 4 回以上あり、どれも要求した版である。

#### O5. 正しく動かない新しい版からの復帰

3 基板で同じ判定です（`<基板>:sw:tls12:ota-rollback`）。設定と、最初に書き込む版は O1〜O3 と同じです。

- 更新: O1〜O3 で使う新しい版の一部を書き換え、基板に登録済みの鍵で署名し直して作る（`tools/ci/rxci_board.py` の `rollback_images`）。次の 2 つを、この順に送る。

| 更新 | 書き換える所 | 起きること |
|---|---|---|
| 1 | 最初に実行する命令を、同じ場所に留まる命令にする | 起動の途中で止まる |
| 2 | 内蔵のルート証明書（AWS IoT Core の RSA 用）の公開鍵を 1 文字変える | 起動するが、サーバを検証できず、AWS IoT Core に接続できない |

- 観測: [`tools/test_ota_rejection.py`](../tools/test_ota_rejection.py) の `--rolled-back-version` が、最大 2,100 秒、UART を読みます。RX671 では、アプリを書いた後に [`tools/test_rx671_ota.py`](../tools/test_rx671_ota.py) の `--expect-rollback` が同じ判定をします。
- 合格: 次の行が、この順序で出る。
  1. 元の版の `Application version`
  2. 更新 1: `Received OTA Job.`・`Activate Image event Received`、ブートローダの `is on trial. start 1 of 3.`・`start 2 of 3.`・`start 3 of 3.`（ウォッチドッグによる再起動）
  3. 更新 2: `Received OTA Job.`・`Activate Image event Received`・`is on trial. start 1 of 3.`、新しい版の `Application version`
  4. 更新 1・2 のそれぞれの後: ブートローダの `the update did not confirm itself. return to the previous firmware.`・`the update was taken back`、元の版の `Application version`、`OTA is failed!`
  5. `No pending jobs.`（元の版での再接続）
- 合格: 更新を確定した行（`New image has higher version`・`The new image is permanent.`）が無い。更新 1 では、新しい版の `Application version` が無い。
- 合格: AWS IoT で、2 つの job の実行状態がどちらも `FAILED` である。
- 合格: TLS の接続が 3 回以上あり、どれも要求した版である。

### OTA の判定（共通）

[`tools/test_ota.py`](../tools/test_ota.py) の `OtaLogAnalyzer.success_proof` が、RX72N と RX671 の OTA の判定です（RX65N は別の試験スクリプトで、上の O2）。

- エラーの文字列が 1 件も出ていない。文字列は `ERROR_PATTERNS` で、`MQTT not connected, exiting!`・`Failed to get job document!`・`signature verification failed`・`Rejected image.`・`Aborted image.`・`The new image cannot be booted, rollback to old image`・`OTA is failed!`・boot loader の `error occurred. please reset your board.` などです。
- TLS の条件を満たす（[TLS の版の見方](#tls-の版の見方)）。
- 次の 4 つの証明のどれか 1 つが、UART の行の順序どおりに成り立つ。期待する版は、更新用のファームウェアの版です。
  1. `strict_markers`: `Received OTA Job.` → `Starting The Download.` → `Downloaded block N of M.` → `Close file event Received` → `Activate Image event Received` → 期待する版の `Application version` → `New image has higher version than current image, accepted!`
  2. `post_reboot_version_and_completion`: 期待する版と違う基準の版 → job → ダウンロードの開始 → ブロック → `software reset...` → 期待する版 → `OTA Completed successfully!`
  3. `ordered_candidate_acceptance_and_completion`: 基準の版 → job → ダウンロードの開始 → ブロック → 期待する版 → accepted → `OTA Completed successfully!`
  4. `ordered_post_download_lifecycle`: 基準の版 → ブロック → close → activate → 再起動の境界（activate の後の `software reset...` か `RX secure boot program`）→ 期待する版 → accepted → `OTA Completed successfully!`
- 単独の `OTA Completed successfully!`、順序のない印の集まり、期待する版と違う版は、成功に数えません。

## 基板ごとの違い

| 項目 | RX72N | RX65N | RX671 |
|---|---|---|---|
| 通信 | Ethernet | Cellular（BG96） | Wi-Fi（Type 1YN） |
| 設定の入れ方 | UART の CLI | Cellular 専用の設定スクリプト | Fleet は build に入れる。MQTT と OTA は provisioner |
| MQTT の観測 | PubSub の demo の行（M1） | PubSub の demo の行（M2） | PubSub の demo の行（M3） |
| OTA の観測のスクリプト | `test_ota.py` | `bg96_ota_monitor.py` | `test_rx671_ota.py`（`test_ota.py` の判定を含む） |
| OTA の後のメモリの余裕 | heap・network buffer | heap | heap・network buffer・Wi-Fi の buffer（O3） |
| TLS の版ごとの build | TSIP だけ | TSIP だけ | software も TSIP も |
| 試験の後 | 動かしたまま | リセットで停止 | リセットで停止。認証情報を持つ領域は消去する |

## 試験で判定しない項目

UART の出力行と試験スクリプトの終了コード だけで合否を判定します。次の事は、動いていても合否に使っていません。

- AWS 側の状態: OTA の job の実行状態、thing・証明書の登録内容、Fleet で作られた資源の中身。
- RX72N の複数の TLS 接続の demo（`ENABLE_MULTI_TLS_DEMO`）: RX72N の software・TSIP のプロジェクトの設定（`demo_config.h`）は、この demo を有効にしています。RX72N の MQTT・Fleet・OTA の判定に、この demo の行は使っていません。
- RX72N の MQTT と Fleet のエラーの行: M1 では合否に使いません。Fleet では、列挙した致命の文字列以外のエラーの行を、5 つの印がそろえば許します。
- RX671 の TSIP の MQTT での topic の購読と publish（M4）。

## 非対象

この CI の試験対象外の項目です。`tools/ci/tests.json`・`rxci.py`・`rxci_board.py` と、そこから起動する試験スクリプトに、該当する流れも判定もありません。

| 非対象 | 補足 |
|---|---|
| IoT Device Tester（IDT） | CI では実行しません（[README](../README.md)、[IDT 検証](details/idt/idt-validation.md)）。`rxci_board.py` は、基板の UART と書き込み器の設定を `tools/idt/targets.json` から読むだけです |
| TLS 1.3 の再開（resumption）と 0-RTT | CI は確かめません。確かめる試験スクリプトは、古い CI と一緒に外したので、今はこの repo に有りません。以前の確認の記録は [README](../README.md) と[検証証跡](details/validation/validation-evidence.md) |
| 複数の TLS 接続の demo の合否 | 上の「試験で判定しない項目」 |
| Fleet の template の異常など、異常系の試験 | 正常に完了する流れだけです。例外は、不正な更新の拒否（[O4](#o4-不正な更新の拒否)）と、証明書を検証できないサーバへの接続の中止です。後者は、3 基板の MQTT の試験で確認します（[M4](#m4-本物と確認できないサーバへの接続の中止)） |
| TLS の版の指定と食い違う接続の拒否 | 見るのは、要求した版で handshake が成功した事です |
| RX65N の Cellular のドライバ単体の試験 | この CI では、MQTT・Fleet・OTA と通信速度の測定に Cellular を使います |
| 電源断 | 基板のリセットは、書き込み器（`rfp-cli`）の操作です。電源の入り切りはしません |
| 長時間の連続運転 | 観測の step の上限は、最大 1,500 秒です |

## 試験の前提

- 各試験の開始時に基板を初期化します。基板の lock を取り、チップ全体を消去し、署名者の公開鍵・boot loader・アプリを書き込みます（RX671 の OTA と MQTT は、provisioner と基準のアプリ）。[基板ごとの試験の流れ](details/ci-pipeline.md#基板ごとの試験の流れ)
- AWS の資源（thing・証明書・OTA の更新・job・S3 のファイル）は、試験中に作成し、試験終了時に削除します。取り消し・時間切れで削除できなかった資源は、`after_script` と `sweep` が削除します。[AWS の試験用資源と sweep](details/ci-pipeline.md#aws-の試験用資源と-sweep)
- 認証情報（device の証明書と鍵、claim 証明書、Wi-Fi の情報）は、CI 変数から job に渡します。値は文書にも log にも書きません。[使う CI 変数の名前](details/ci-pipeline.md#使う-ci-変数の名前)
- 基板は 1 枚ずつ専用に使い、同じ基板の試験は同時に 1 本です。[基板の排他](details/ci-pipeline.md#基板の排他)

## 通信性能のベンチマークの条件の一覧

夜の定期実行（`PROFILE=full`）では、次の 12 条件を、3 基板で、software と TSIP の両構成で測ります。
計 72 通りの測定は、AWS IoT の機能を確かめる 48 試験とは別に数えます。

- 基板は RX72N（Ethernet）、RX65N（Cellular、BG96）、RX671（Wi-Fi、Type 1YN）の 3 種類です。
- 通信は TCP、TLS 1.2、TLS 1.3 の 3 種類です。TCP でも構成ごとにファームウェアが異なります。
- SINK は基板からの送信、SOURCE は基板での受信です。
- 各方向で 1 接続と同方向 2 接続を測ります。2 接続では合計速度と公平性の指標を記録します。

### 条件の一覧

番号は 3 基板で同じです。1 基板ごとの値は `BENCH-01@RX65N` のように表します。

| 条件番号 | 通信 | 向き | 同時の本数 |
|---|---|---|---|
| `BENCH-01` | TCP | SINK | 1 本 |
| `BENCH-02` | TCP | SINK | 2 本 |
| `BENCH-03` | TCP | SOURCE | 1 本 |
| `BENCH-04` | TCP | SOURCE | 2 本 |
| `BENCH-05` | TLS 1.2 | SINK | 1 本 |
| `BENCH-06` | TLS 1.2 | SINK | 2 本 |
| `BENCH-07` | TLS 1.2 | SOURCE | 1 本 |
| `BENCH-08` | TLS 1.2 | SOURCE | 2 本 |
| `BENCH-09` | TLS 1.3 | SINK | 1 本 |
| `BENCH-10` | TLS 1.3 | SINK | 2 本 |
| `BENCH-11` | TLS 1.3 | SOURCE | 1 本 |
| `BENCH-12` | TLS 1.3 | SOURCE | 2 本 |

測定用の project のログと [`tools/ci/tests.json`](../tools/ci/tests.json) の `benchmarks` は、3 基板の通し番号（`BENCH-01`〜`36`）を使います。この repo が、結果を保存する時に上の番号へ読み替えます。

### 条件の数

| 基板 | 条件数 | software | TSIP | 測定数 | ベンチマークのビルド数 |
|---|---:|---:|---:|---:|---:|
| RX72N | 12 | 12 | 12 | 24 | 3 |
| RX65N | 12 | 12 | 12 | 24 | 3 |
| RX671 | 12 | 12 | 12 | 24 | 4 |
| 合計 | 36 | 36 | 36 | 72 | 10 |

### ベンチマークのビルドの単位

1 行が 1 ビルドです。共用するブートローダや認証情報の書き込み用プログラムは含めません。
RX72N と RX65N の software は、同じビルドで TLS 1.2 と 1.3 を測ります。
RX65N の `rx65n:sw:tls12:speed` も TLS 1.3 を含みます。RX671 の software と全基板の TSIP は
TLS の版ごとに分けます。TCP は TLS 1.2 を含むビルドで測ります。

| 基板 | 実装 | BENCH 番号 | プロジェクト | ビルド名 |
|---|---|---|---|---|
| RX72N | software | 01〜12 | [178][bench-178] | `rx72n:sw:speed` |
| RX72N | TSIP | 01〜08 | [142][bench-142] | `rx72n:tsip:tls12:speed` |
| RX72N | TSIP | 09〜12 | [190][bench-190] | `rx72n:tsip:tls13:tsip` |
| RX65N | software | 01〜12 | [146][bench-146] | `rx65n:sw:tls12:speed` |
| RX65N | TSIP | 01〜08 | [146][bench-146] | `rx65n:tsip:tls12:speed` |
| RX65N | TSIP | 09〜12 | [146][bench-146] | `rx65n:tsip:tls13:speed` |
| RX671 | software | 01〜08 | [212][bench-212] | `rx671:sw:tls12:software-all` |
| RX671 | software | 09〜12 | [212][bench-212] | `rx671:sw:tls13:software-tls13` |
| RX671 | TSIP | 01〜08 | [221][bench-221] | `rx671:tsip:tls12:lanbench-tls12` |
| RX671 | TSIP | 09〜12 | [221][bench-221] | `rx671:tsip:tls13:lanbench-tls13` |

[CI/CD 運用](details/ci-pipeline.md#夜の定期実行)に従い、比較用の測定は夜の定期実行から除きます。

- `PROFILE=benchmark` で RX72N を選ぶと、[190][bench-190] の `rx72n:sw:tls13:software-throughput` でも
  BENCH-09〜12 を測り、[178][bench-178] と比較できます。全基板を選んだ場合は比較用の 1 ビルド・4 件を含め、
  11 ビルドで 76 件を記録します。条件数は増えません。
- RX72N の [TSIP 互換方式][bench-282] は、上表の TSIP 保護方式とは別のプロジェクトです。夜の 72 通りには含めません。
- 通常の MR（`PROFILE=build`）では、試験用 32 種類と RX72N の TSIP 互換方式の試作 1 種類をビルドします。
  通信速度のベンチマークはビルドも測定も行いません。

### OTA の時間

OTA の試験 12 件で、UART のログの時刻から次の時間を求め、試験結果のページに載せます。合否の基準はありません。合格した試験の値だけを記録します。

| 番号 | 区間（ダウンロードの開始から） | TLS | 終わりの行 |
|---|---|---|---|
| `OTA-TIME-01`・`02` | 受信の完了まで | 1.2・1.3 | `Close file event Received` |
| `OTA-TIME-03`・`04` | 更新の確定まで | 1.2・1.3 | 新しい版の `New image has higher version than current image, accepted!` |

RX65N では、試験スクリプトが activate の 15 秒後にアプリをリセットします。更新の確定までの時間は、この待ち時間を含みます。

### 対象外

次は各 project の試験に残します。通信の速度を測る条件の数には入れません。

| 測定項目・確かめる事 | project | 対象外の理由 |
|---|---|---|
| TLS 1.3 の再開と 0-RTT | [190][bench-190]、[212][bench-212]、[221][bench-221] | 再開と早期データの受理を確かめる試験です。212 の TLS 1.3 の速度は `software-tls13` で計測します |
| heap などの資源の余裕 | [221][bench-221] など | 容量の検査は、使う領域が収まるかを確かめます |
| 暗号の単体の速度 | [139][bench-139]・[140][bench-140]・[141][bench-141]・[189][bench-189] | 暗号演算や鍵処理を単体で測ります |
| Cellular のドライバ | [234][bench-234] | ドライバの API や待ち時間の動作を確かめます |

[bench-178]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/mbedtls
[bench-142]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/tsip_mbedtls
[bench-190]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/tsip_mbedtls13
[bench-146]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/ck-rx65n/bg96-bench
[bench-212]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/ek-rx671/benchmark/mbedtls
[bench-221]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/ek-rx671/benchmark/tsip_mbedtls
[bench-282]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/tsip_compat_mbedtls
[bench-139]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/tsip
[bench-140]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/tsip_tls
[bench-141]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/mbedtls-primitive
[bench-189]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/tsip_tls13
[bench-234]: https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/r_cellular/test

## 試験結果の置き場

- [試験結果のページ](https://oss.pages.gitlab.saffti.jp/import/github/renesas/iot-reference-rx/)に、直近 14 回の夜の結果と、リリースごとの結果があります。作り方は[CI/CD 運用](details/ci-pipeline.md#試験結果のページ)にあります。
- 通信速度は、子パイプラインの `record benchmark <ビルド名>` ジョブの成果物
  `out/benchmarks/<ビルド名>/records.json` に kbps で記録します。フォルダ名では `:` を `-` に置き換えます。
  成果物の保存期間は 30 日です。[夜の定期実行 #28319](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/28319) の
  [子パイプライン #28321](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/28321) では、10 ジョブで 72 通りを記録しました。

- 試験 job の artifact `out/logs/` に、`junit.xml`（試験の成否と失敗の理由 1 行）があります。14 日間残ります。GitLab の pipeline の画面の Tests に出ます。
- 観測の UART の全文は `observe.log` です。ほかの file は、[失敗した時に見る file](details/ci-pipeline.md#失敗した時に見る-file)にあります。
