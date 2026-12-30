# FreeRTOS LTS IoT Reference for Renesas RX

**▶ 試験結果を見る: https://oss.pages.gitlab.saffti.jp/import/github/renesas/iot-reference-rx/**

[Renesas公式版](https://github.com/renesas/iot-reference-rx)を、RX72N、RX65N、RX671へ
展開したFreeRTOS / AWS IoT実機検証用フォークです。MQTT、OTA、Fleet Provisioning、
TSIP（ハードウェア暗号）をGitLab CIで検証します。

ベースはFreeRTOS `202604.00-LTS-rx`、本書の対象は
`v202604.00-LTS-rx-1.0.0-saffti-1.6.0`です。
変更点は[Changelog](Changelog.md)を参照してください。

## 対応ターゲット

| ターゲット | 接続 | 主なプロジェクト |
|---|---|---|
| RX72N Envision Kit | Ethernet | [software](Projects/aws_ether_rx72n_envision_kit/) / [TSIP](Projects/aws_ether_rx72n_envision_kit_tsip/) |
| CK-RX65N V1 | BG96 Cellular | [software](Projects/aws_bg96_ck_rx65n/) / [TSIP](Projects/aws_bg96_ck_rx65n_tsip/) |
| EK-RX671 | Murata Type 1YN Wi-Fi | [software](Projects/aws_wifi_rx671_ek/) / [TSIP](Projects/aws_wifi_rx671_ek_tsip/) |

RX72Nには[TLS 1.2のTSIP互換方式（試作）](Projects/aws_ether_rx72n_envision_kit_tsip_compat/)もあります。
この方式のMQTT試験は、通常の36試験とは別に実行します。

RX65N/BG96の通信実装は[`r_cellular`のBG96対応fork](docs/details/cellular/rx65n-cellular.md)です。
FreeRTOS Cellular Interfaceへの移行は行いません。

## 代表性能

### 通信

`SINK`はMCUから対向への送信、`SOURCE`は対向からMCUへの受信です。
TLSは1.2の測定値で、`software`はソフトウェア暗号、`TSIP hardware`はMCU内蔵暗号を示します。

| ターゲット | 接続 | 方式 | SINK | SOURCE | 固定測定 |
|---|---|---|---:|---:|---|
| RX72N Envision Kit | Ethernet | TCP | 84.373 Mbps | 94.154 Mbps | [`RX72N@840c6451`](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/readme/-/blob/840c64514f2ac55bbe4d7101596f56ae55fde833/README.md#merged-main-ether-transport) |
| RX72N Envision Kit | Ethernet | TLS（software） | 4.189 Mbps | 4.434 Mbps | 同上 |
| RX72N Envision Kit | Ethernet | TLS（TSIP hardware） | 43.113 Mbps | 54.448 Mbps | 同上 |
| EK-RX671 | Murata Type 1YN Wi-Fi | TCP | 平均42.5 Mbps | 平均46.2 Mbps | [`RX671@e247d8fe`](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/ek-rx671/benchmark/readme/-/blob/e247d8fe81e89731062cbf321e5fd12668f397ae/README.md#単一セッション正式性能) |
| EK-RX671 | Murata Type 1YN Wi-Fi | TLS（software） | 2.250 Mbps | 2.110 Mbps | 同上 |
| EK-RX671 | Murata Type 1YN Wi-Fi | TLS（TSIP hardware） | 38.633 Mbps | 33.428 Mbps | 同上 |
| CK-RX65N V1 | BG96 Cellular | TCP | 0.124 Mbps | 0.144 Mbps | [`RX65N@1b9ea826`](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/ck-rx65n/bg96-bench/-/blob/1b9ea82608efcd4bffcfb2991d4f507faea200fe/README.md#最新性能) |
| CK-RX65N V1 | BG96 Cellular | TLS（software） | 0.113 Mbps | 0.132 Mbps | [job #115740](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/jobs/115740) |
| CK-RX65N V1 | BG96 Cellular | TLS（TSIP hardware） | 0.119 Mbps | 0.133 Mbps | [job #115741](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/jobs/115741) |

接続媒体、payload、対向、統計方法が異なるため、媒体間の直接比較には使えません。
RX65N/BG96のTLSは、`2f825187`で1接続の送信（`BENCH-17`）と受信（`BENCH-19`）を測定した値です。

### OTA

AWS IoT MQTT OTA / software TLS 1.2の単発実測です。時間はダウンロード開始を起点とし、転送・flash書込みを含みます。

| ターゲット | 接続 | payload | ダウンロード | 更新確定まで | 固定測定 |
|---|---|---:|---:|---:|---|
| RX72N Envision Kit | Ethernet | 1,834,496 B | 23.68秒 | 75.11秒 | [job #70280](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/jobs/70280) |
| EK-RX671 | Murata Type 1YN Wi-Fi | 785,920 B | 20.45秒 | 53.12秒 | [job #62156](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/jobs/62156) |
| CK-RX65N V1 | BG96 Cellular | 785,920 B | 143.51秒 | 204.96秒 | [job #70279](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/jobs/70279) |

測定区間・SHA・条件は[OTA性能](docs/details/validation/ota-performance.md)を参照してください。TSIP構成の時間は未測定です。

## 現在の検証状態

mainの`80ca7d1d`で[夜間の定期実行](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/28319)（`PROFILE=full`）を行い、
[子パイプライン](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/28321)の全106ジョブが成功しました。

| 項目 | 状態 |
|---|---|
| AWS IoT MQTT / OTA / Fleet Provisioning | 3基板 × software / TSIP × TLS 1.2 / 1.3 × 3機能の36試験に合格 |
| 通信速度 | 3基板 × software / TSIP × TCP / TLS 1.2 / TLS 1.3 × 送信 / 受信 × 1接続 / 同方向2接続の72通りを測定 |
| TLS 1.3 resumption / 0-RTT | 旧構成のLANBENCH対向で全6環境を5回連続確認済み（共通化後のTSIP 0-RTTは未対応） |

通信速度は子パイプラインの`record benchmark …`ジョブの成果物
`out/benchmarks/<ビルド名>/records.json`で確認できます。フォルダ名はジョブ名の
`record benchmark `に続く部分の`:`を`-`に置き換えたものです。
試験だけを実行する時は`PROFILE=full`と`BENCHMARK=false`、通信速度だけを測る時は
`PROFILE=benchmark`と`BOARD`を指定します。詳細は[CI/CD運用](docs/details/ci-pipeline.md)を参照してください。

要求ごとの試験の有無、毎晩の試験の合否、通信速度は[試験結果のページ](https://oss.pages.gitlab.saffti.jp/import/github/renesas/iot-reference-rx/)で確認できます。
過去の個別の検証は[検証結果](docs/details/validation/validation-evidence.md)を参照してください。AWS IoT Coreは
SessionTicketを発行しないため、resumption / 0-RTTはLANBENCHで確認しています。

## IoT Device Tester（IDT）

IDTは3ターゲットが対象です。現在のCI（[CI/CD運用](docs/details/ci-pipeline.md)）は、IDTを実行しません。
過去の結果、試験条件、終了状態は[IDT検証](docs/details/idt/idt-validation.md)を参照してください。

| 環境 | `IDT_TARGET` | 実機IDTの証跡 |
|---|---|---|
| RX72N Envision Kit / Ethernet | `rx72n-ethernet` | 以下の限定試験 |
| CK-RX65N V1 / BG96 | `rx65n-bg96` | 旧構成で PKCS #11 Core 10/10 PASS、Transport・MQTT・OTA PAL に FAIL |
| EK-RX671 / Type 1YN Wi-Fi | `rx671-wifi` | 旧構成で Transport 9 件 PASS、必須 5 件の結果なし（未完了） |

RX65N・RX671 は現行基盤での実機 IDT が未確認です。実行ごとの結果とソースのコミットは[RX65N・RX671 の過去の実機結果](docs/details/idt/idt-validation.md#rx65nrx671-の過去の実機結果)を参照してください。

以下の実測環境: **RX72N Envision Kit / Ethernet / software TLS**、ishiguro-pc（Windows x86_64でビルド、
Ubuntu WSL 2 / x86_64でIDT実行）、RPi #1（書込み・UART中継）、AWS東京リージョン。
IDT **4.9.0 / FRQ_2.5.0**での結果（2026-09-28まで）です。

| 主要項目 | 結果 |
|---|---|
| FreeRTOS版照合 | FAIL（202604.00-LTS未対応） |
| TLS transport | 14/14 PASS |
| MQTT | 6 FAIL（IDT: MQTT 3.1.1 / 実装: MQTT 5） |
| PKCS #11 | 基本API 10 PASS、ECC object / signは未実行 |
| OTA PAL | 14 assertions PASS、対象外1件のIGNOREをIDTがFAILと判定 |
| OTA MQTT E2E | 新版更新・同版・信頼されない証明書の3ケースPASS、全13ケースは未完了 |
| 全IDT | **未合格**（異なるSHA・試作を含む部分試験） |

運用・リリース要件と各結果の証跡は[IDT検証](docs/details/idt/idt-validation.md)を参照してください。

## 最短の開始方法

```bash
git clone --recursive https://github.com/HirokiIshiguro/iot-reference-rx.git
```

[Getting Started Guide](Getting_Started_Guide.md)と対象Project READMEから開始してください。
認証情報はリポジトリへ保存しません。

## 詳細資料

[試験仕様（36試験の合否の基準）](docs/test-specification.md) / [CI/CD運用（pipelineを手動で起動する時の変数の表）](docs/details/ci-pipeline.md) / [検証証跡](docs/details/validation/validation-evidence.md) /
[TSIP構成](docs/details/tsip/tsip-integration-plan.md) / [変更履歴](Changelog.md) /
[ハードウェア・ツール現行値](https://gitlab.saffti.jp/oss/infra/hardware-config)

## ライセンス

本体は[MIT License](LICENSE)です。依存ライブラリには各ソース記載のライセンスが適用されます。
