# Changelog

safftiリリースで利用者から見える変更を、新しい順にまとめます。
最初のsafftiタグはRenesas公式`v202406.04-LTS-rx-1.2.0`との差分、それ以降は直前のsafftiタグとの差分です。
個別pipelineの一覧は[実機検証マトリクス](docs/details/validation/validation-evidence.md)へ集約します。

## リリース一覧

| Tag | 主な内容 |
|---|---|
| [v202604.00-LTS-rx-1.0.0-saffti-1.6.0](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/tags/v202604.00-LTS-rx-1.0.0-saffti-1.6.0) | TSIPを使う構成でサーバ証明書の検証を必須化、RX72N・RX65NのLittleFSを32 KiBに拡張、RX72N・RX65Nの受信の不具合の修正、通信速度72通りの測定 |
| [v202604.00-LTS-rx-1.0.0-saffti-1.5.1](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/tags/v202604.00-LTS-rx-1.0.0-saffti-1.5.1) | `r_cellular`を`1.13.saffti-custom.8`へ更新（GNSSのAPI、`+CME ERROR:`の扱い） |
| [v202604.00-LTS-rx-1.0.0-saffti-1.5.0](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/tags/v202604.00-LTS-rx-1.0.0-saffti-1.5.0) | 実機CIの書き直し（36試験）、RX 3環境の共通化、BG96の`r_cellular`復帰、機能仕様書・実装仕様書・試験仕様書 |
| [v202604.00-LTS-rx-1.0.0-saffti-1.4.0](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/tags/v202604.00-LTS-rx-1.0.0-saffti-1.4.0) | EK-RX671 + Type 1YN、横断性能、fixed-SHA AWS IoT 5-run |
| [v202604.00-LTS-rx-1.0.0-saffti-1.3.0](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/tags/v202604.00-LTS-rx-1.0.0-saffti-1.3.0) | TLS 1.3 session resumption / 0-RTTとnightly matrix |
| [v202604.00-LTS-rx-1.0.0-saffti-1.2.0](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/tags/v202604.00-LTS-rx-1.0.0-saffti-1.2.0) | TSIP + TLS 1.3 MQTT / OTA / Fleet Provisioning |
| [v202604.00-LTS-rx-1.0.0-saffti-1.1.0](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/tags/v202604.00-LTS-rx-1.0.0-saffti-1.1.0) | TSIP基盤、TLS 1.3、実機focused matrix |
| [v202604.00-LTS-rx-1.0.0-saffti-1.0.0](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/tags/v202604.00-LTS-rx-1.0.0-saffti-1.0.0) | FreeRTOS 202604.00 LTS-rxとBG96リファレンス |
| `v202406.01-LTS-rx-1.1.1-saffti-1.0.0` | 最初のsafftiタグ、RX72N実機CIリファレンス |

## 未リリース

### 変更

- 今と同じ版と、今より古い版へのOTAを、アプリとブートローダの両方で拒否します。イメージの署名の対象に、版から作った番号を入れました。更新の面の切り替えは、アプリではなく、ブートローダが確認の後に行います。開発中も、OTAで更新するには版を上げる必要があります。UARTでの初回の書き込みと、書き込みツールでの書き込みは変わりません。
- OTAで更新した新しい版が、起動しない時、異常で止まる時、10分以内にAWS IoT Coreへ接続できない時、更新を確定できない時に、元の版へ戻ります。元の版は、更新の失敗をAWS IoT Jobsに通知します。
- 約35秒の間、割り込みが止まると、ウォッチドッグで再起動します。
- RX72Nで、Ethernetのリンクが切れて戻った時に、DHCPでIPアドレスを取り直し、AWS IoT Coreに接続し直します。以前は、前のIPアドレスのまま通信を続けていました。
- RX72Nで、DHCPサーバの応答が無い時に、固定のIPアドレスを使いながら、約60秒ごとにDHCPを試します。以前は、再起動するかリンクが切れるまで試しませんでした。
- RX72Nで、DHCPのリースを更新できない時に、期限まで今のIPアドレスを使い、更新を繰り返します。以前は、約35秒でIPアドレスを失いました。
- RX671で、Wi-Fiのアクセスポイントとの接続が切れた時と、起動の時に接続できない時に、自動で接続し直します。DHCPの処理も、RX72Nと同じにしました。以前は、再起動するまで接続しませんでした。
- RX65Nで、携帯網への接続が切れた時と、起動の時に接続できない時に、自動で接続し直します。サーバへの接続が5回続けて失敗したら、通信モジュールを起動し直します。

### 修正

- 署名の無いOTAの更新を拒否した後も、次の更新を受け取ります。以前は、再起動するまで次の更新を受け取りませんでした。
- サーバに切断された時に、すぐに接続し直します。以前は、MQTTの応答を待っている間に切断されると、接続し直さずに止まることがありました。

### 試験

- 起動しない版と、サーバを検証できない版から、元の版に戻る試験を、3基板に追加しました。
- 通信路の切断から接続し直す試験を、3基板に追加しました。RX72NとRX671では、DHCPサーバの応答が無い状態からの回復も確認します。
- サーバに切断された後に、間隔を延ばしながら接続し直すことを、3基板のMQTTの全試験で確認します。
- 署名の無いOTAの更新と、登録していない鍵で署名した更新を拒否する試験を、3基板に追加しました。
- **テスト番号を、基板に依存しない番号に変えました。** 同じ試験は 3 基板で同じ番号です。1 基板ごとの結果は
  `IREF-MQTT-001@RX671`のように表します。1.6.0までの番号との対応は
  [試験仕様](docs/test-specification.md#旧番号との対応)にあります。

### 今後の課題

- RX Ethernet TXのbusy pollをTX complete IRQ待機へ変更し、有限timeoutと
  EDMAC異常時の復帰を実機確認します。
- SDIO / WHD / FreeRTOS+TCP境界の待ち時間を追加分析します。
- RX72N経由でセカンダリMCUを更新するOTAリファレンスを追加します。

## v202604.00-LTS-rx-1.0.0-saffti-1.6.0

### 変更

- **RX72N・RX65NでLittleFSを32 KiBにする前に、ブートローダを更新してください。**
  アプリのOTAではブートローダは更新されません。新規フォーマットではデータフラッシュ全域の
  32 KiBを使います。既存の16 KiBは容量と内容を保ったまま開きます。RX671は従来どおり8 KiBです
  （[LittleFSの設定](Common/littlefs_common/README.md)）。
  RX65NではLittleFSの領域と重なっていた未使用のセクションの配置指定も削除しました。
- TSIPを使う構成のTLS接続で、サーバ証明書の検証を常に必須にしました。
  ルートCAの検証、証明書チェーンの検証、ホスト名の照合のどれかに失敗すると、接続を中止して理由をログに出します。
  TSIPに登録した機器の鍵で接続する時、使えるルートCAの鍵はRSA-2048だけです。
  **ほかの鍵のルートCAを使っている場合は、RSA-2048のルートCAに替えてください。**
- TSIPを使う構成で、受信した公開鍵と署名の長さを検査し、正しくない時は接続を中止します。
- RX671でも、Mbed TLSの乱数のシード値をTSIPから取得します。
  **RX671で作成済みの機器の鍵は、作り直してください。**
- 3基板共通の[LittleFSのAPI](Common/littlefs_common/lfs_common_data.h)に、排他制御を行いながら
  ファイルのカスタム属性を読み書き・削除する関数を追加しました。
- RX72NのEthernetでは、基板のユニークIDからMACアドレスを生成します。
  送信ディスクリプタを2個から4個に増やし、フレームごとの送信完了待ちをやめ、
  次のディスクリプタが使用中の時だけ最長100 ms待つようにしました
  （[!279](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/279)）。
- FreeRTOS+TCPを`V4.4.1`から、SAFFTI版の`release-v4.4.1.saffti-custom.4`へ変更しました。
  - 連続した受信に対するACKを、RX72Nでは2セグメントごと、RX671では4セグメントごとに返します
    （[#274](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/274)）。
    これまでは、受信が続く間、ACKを最大20 ms遅らせていました。
    間隔は、`FreeRTOSIPConfig.h`の`ipconfigTCP_ACK_SEGMENTS`で変更できます。
  - RX72NのEthernetで、使わないフレームを、受信バッファを確保する前に捨てます
    （[#278](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/278)）。
    ARPやSSDPの一斉送信で受信バッファが無くなり、必要なフレームも失うことがある不具合を修正しました。
  - この変更で、RX72Nは、LLMNRとmDNS以外のIPv4マルチキャストを、既定では受信しなくなります。
    受信するアプリケーションでは、`FreeRTOSIPConfig.h`で`ipconfigRX_ETHER_RECEIVE_IPv4_MULTICAST`を`ipconfigENABLE`にしてください。
  - RX72Nで、DHCPの応答を待つ間に続けて届いたフレームを捨てることがある不具合を修正しました
    （[!325](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/325)）。
- RX671のWi-Fiでは、SDIOのCMD53転送にDTCを使えるよう、Cのヒープを8 KiBから16 KiBに増やしました。
  TSIP構成ではソフトウェアAESのテーブルをROMに移し、MQTT接続時にTLSの最大フラグメント長を
  要求しない設定にしました（[!272](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/272)）。
- FreeRTOS+TCPでIPv4の名前解決結果がキャッシュにない時は、DNSサーバのARP解決を最長1秒待ってから
  問い合わせます。ARP解決に失敗してもDNSの問い合わせを続けます。
- RX72N・RX65NではアプリがUARTの送信端子を初期化します。ブートローダの端子設定に依存しません。
- RX65N/BG96の`r_cellular`を`1.13.saffti-custom.8`から`1.13.saffti-custom.10`へ更新しました
  （[#292](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/292)）。
  - 受信中にタスクが切り替わると文字が欠け、通信が途中で止まることがある不具合を修正しました。
  - BG96の送信バッファが満杯の時、再送を20回で打ち切らず、`timeout_ms`の期限まで続けます。
  - BG96から受け取ったデータの一部が失われた時は、受信をエラーで終えます
    （[#298](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/298)）。
    これまでは、失われたことを知らせずに、次のデータを返していました。
- RX72Nで、シリアル端末から続けて送った文字を取りこぼし、コマンドが実行されないことがある不具合を修正しました
  （[#294](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/294)）。
  液晶の表示を更新する間も、ほかの割り込みを受け付けます。
- TSIPの初期化や乱数の取得に失敗した時は、Mbed TLSに`MBEDTLS_ERR_ENTROPY_SOURCE_FAILED`を返します。
- RX72Nの有線LAN向けに[TLS 1.2のTSIP互換方式](Projects/aws_ether_rx72n_envision_kit_tsip_compat/)を試作しました。
  ハンドシェイクと証明書の処理はソフトウェアで行い、AES-128-GCMのレコード処理にTSIPを使います。
- RX72Nのブートローダが署名鍵の切り替えに対応しました。更新候補の署名は現在の鍵で検証します。
  `RX_BOOTLOADER_REQUIRE_NEWER_RELEASE`を有効にすると、現在より大きい release 番号の
  ファームウェアだけを受け付けます。空の基板にUARTで書き込めるよう、既定では無効です。

### ビルドと設定

- 3基板のe² studioプロジェクトでソースの参照先を整理し、CC-RXの並列ビルド数を自動設定にしました。
  RX72NのアプリではSmart Configuratorが生成したBSP設定をそのまま使います。
- [RX72Nのブートローダ](Projects/boot_loader_rx72n_envision_kit/README.md)のビルドにはPython 3とGitを使います。
  起動ログの`Bootloader:`行で共通コードのコミットとビルドの識別子を確認できます。
- RX671のWi-Fi設定を環境変数で渡す時は、`SAFFTI_001_WIFI_SSID`と`SAFFTI_001_WIFI_PASSPHRASE`を使います。
- RX65Nの`bg96_bootloader_integration.py`は、既定では指定したUARTだけを開きます。
  ほかのポートも自動で探す時は`BG96_BOOTLOADER_AUTO_PROBE=true`を指定します。

### CI

- **`PROFILE=full`で基板の全試験を選ぶと、通信速度も測定します。**
  試験だけを実行する時は`BENCHMARK=false`、速度だけを測る時は`PROFILE=benchmark`を指定します。
  測定する基板は`BOARD`で選びます。RX72NのTLS 1.3の比較用測定は`PROFILE=benchmark`で実行します。
- 3基板でTCP・TLS 1.2・TLS 1.3の送受信を、接続1本と同方向2本で測定します。
  software・TSIPの両構成で計72通りです。子パイプラインの`record benchmark …`ジョブの成果物
  `records.json`に速度（kbps）を記録します。2本同時の場合は合計速度と公平性の指標を記録します。
- RX72NのTSIP互換方式のMQTT試験は通常の36試験に含みません。
  `BOARD`・`BACKEND`・`TLS`・`FEATURE`を`all`のままにして、
  `PROFILE=full`と`TEST=^rx72n:compat:tls12:mqtt$`で個別に実行します。
- AWS IoT、Fleet Provisioning、OTA、Wi-Fiの設定に`/oss`グループの共通変数を使います。
  変数名と手動実行の手順は[CI/CD運用](docs/details/ci-pipeline.md)を参照してください。

### 文書

- [割り込み優先度一覧](docs/rtos-interrupt-priority-list.md)に、各基板の割り込みの優先度と処理の流れをまとめました。
- [SBOM](sbom.spdx)に、入れ子のサブモジュールを含む依存関係と固定したコミットを記載しました。

### 既知の制限

- RX72Nは、LANのリンクが切れて戻っても、DHCPでIPアドレスを取り直しません。
  別のネットワークへ接続し直した時は、再起動してください（[#263](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/263)）。
- RX72Nは、DHCPの応答が約35秒ないと固定のIPアドレスに切り替わり、再起動するまでDHCPを試しません
  （[#279](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/279)）。
- RX72Nは、受信したIP・TCP・UDPのチェックサムを検査しません（[#275](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/275)）。
- RX65Nは、DNSのエラーを受け取っても、失敗と判断するまで15秒待ちます（[#290](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/290)）。
- RX671は、Wi-Fiのアクセスポイントが約90秒止まって戻った後に、MQTTの接続が回復するかを確認していません
  （[#293](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/work_items/293)）。

### 検証

- mainの`80ca7d1d`で[夜間の定期実行](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/28319)（`PROFILE=full`）を行い、
  [子パイプライン](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/28321)の全106ジョブが成功しました。

## v202604.00-LTS-rx-1.0.0-saffti-1.5.1

### 変更

- RX65N/BG96の`r_cellular`を`1.13.saffti-custom.7`から`1.13.saffti-custom.8`へ更新しました。
  - BG96のGNSSを使うAPI（`R_CELLULAR_GnssStart`、`R_CELLULAR_GnssGetLocation`、`R_CELLULAR_GnssStop`）が
    増えました。このrepoのアプリは使っていません。
  - BG96の`+CME ERROR:`応答で、待っているATコマンドがエラーとして終わるようになりました。
    旧版はこの応答を認識せず、タイムアウトまで待つ可能性がありました。
  - 変更の詳細は[`r_cellular`のREADME](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/fitmodules/r_cellular/r_cellular/-/blob/v1.13.saffti-custom.8/README.md)にあります。

## v202604.00-LTS-rx-1.0.0-saffti-1.5.0

### 変更

- RX72N・RX65N・RX671の3環境で、依存関係とビルド構成を共通化しました。原本のsubmodule、
  dual-bank、CC-RXの最適化とlink順、用途別のMbed TLS設定をそろえ、bootloaderを
  `lib/rx_bootloader`に置きました
  （[!223](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/223)）。
- RX65N/BG96の通信経路を、FreeRTOS Cellular Interfaceから`r_cellular`（submodule）へ戻しました
  （[!225](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/225)）。
- RX65N/BG96で、送信の拒否（`CELLULAR_ERR_SEND_REJECTED`）を共通の`TCP_SOCKETS_ERRNO_ERROR`へ、
  未接続（`SOCKET_NOT_READY`）を`ENOTCONN`へ変換するようにしました。切断後の送信エラーが
  送信0 byteとして隠れなくなります。`r_cellular`は`1.13.saffti-custom.7`です
  （[!237](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/237)）。

### CI

- CIを全面的に書き直しました。基板3種（RX72N・RX65N・RX671）× TLS実装2種（software・TSIP）×
  TLS 1.2 / 1.3 × 機能3種（MQTT・OTA・Fleet Provisioning）の36試験を、
  `<基板>:<backend>:<tls>:<feature>`の形式の名前で選択して実行します。
- **pipelineを手動で起動する時の変数が変わりました。** `PROFILE`（`check` / `build` / `smoke` / `full` / `doctor`）、
  `BOARD`、`BACKEND`、`TLS`、`FEATURE`、`REPEAT`、`REBUILD`、`TEST`を使います。
  従来の`PIPELINE_PROFILE`、基板ごとの`*_TEST_SCOPE`・`*_TLS_BACKEND`、`RUN_*`は使いません。
  指定しても、CIは警告を出さずに無視します。
- 基板・機能ごとに分かれていた旧jobの名前（`build_…`、`flash_…`、`test_…`など）はありません。
  子pipelineのjobは試験の名前で並びます。
- IDT（IoT Device Tester）を実行するjobは、新しいCIにありません。
- 変数の値と実行するjobの対応表、基板ごとの手順、試験が失敗した時に確認するファイルは[CI/CD運用](docs/details/ci-pipeline.md)にあります。

### 文書

- root READMEを1分で概況把握できる構成へ再編し、Changelog、対応ターゲット、検証状態、
  固定SHAの代表通信性能へ直接移動できるようにしました。
- 1.4.0で載せていた代表通信性能の複数の表を、ターゲット・接続・方式（TCP、software TLS、
  TSIP hardware TLS）ごとのSINK / SOURCEの1つの表に再編しました。OTAのダウンロードと
  更新確定までの時間の表を追加しました。
- `Getting_Started_Guide.md`を日本語化し、GitLabが生成する日本語見出しanchorへ
  同一repository内の参照を追従させました。
- CI運用と個別の実機証跡を、それぞれ`docs/details/ci-pipeline.md`と
  `docs/details/validation/validation-evidence.md`へ分離しました。
- 機能仕様書[`docs/architecture.md`](docs/architecture.md)を追加しました。要求、機能と仕様書キー、
  C4の2〜4段目、起動シーケンス、資源の配分を示します。
- 機能ごとの実装仕様書（[MQTT](docs/details/mqtt.md)・[OTA](docs/details/ota.md)・
  [Fleet Provisioning](docs/details/fleet-provisioning.md)）を追加しました。UARTに出す行と、決まりと試験の対応を示します。
- **試験の番号が変わりました。** `RXCI-001`〜`036`を廃止し、`IREF-MQTT-001`の形のテスト番号を
  `tools/ci/tests.json`の`ids`に固定しました。[試験仕様](docs/test-specification.md)は、
  テスト番号・期待値・対象外・状態の一覧表にしました。
- [全体の試験結果](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/blob/566bed2cd4012e50f2f124e6eb1b49f416e695c3/docs/details/validation/all-test-results.md)を追加しました。

### 検証

- 36試験を各3回実行した[pipeline 17303](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/17303)で、108 jobすべてが成功しました
  （うち2 jobは再試行で成功）。OTAの12試験は、修正の後の[pipeline 17336](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/17336)でも
  すべて成功しました。詳細は[全体の試験結果](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/blob/566bed2cd4012e50f2f124e6eb1b49f416e695c3/docs/details/validation/all-test-results.md)にあります。

## v202604.00-LTS-rx-1.0.0-saffti-1.4.0

### 追加

- EK-RX671 + Murata Type 1YN Wi-Fiを、software / TSIPのAWS IoTリファレンスとして
  統合しました。WHD / SDIO、FreeRTOS+TCP、MQTT、OTA、Fleet Provisioning、
  boot loader、実機CIを含みます。
- TSIP network transportへ、接続単位でMaximum Fragment Length拡張を制御する
  `disableMaxFragmentLengthExtension`を追加しました。

### 改善

- RX Ethernet送信へ複数descriptorを使うTX pipelineと診断counterを追加しました。
  RX72Nの代表測定は固定SHAの[benchmark README](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/benchmark/readme/-/blob/840c64514f2ac55bbe4d7101596f56ae55fde833/README.md)に集約しています。
- RX671でTracealyzer / J-Link RTTによるpayload区間のCPU負荷測定と、
  software / TSIPの性能比較を再現できるようにしました。

### 検証

- RX671 software / TSIPのMQTT、OTA、Fleet ProvisioningをTLS 1.2 / 1.3で含む
  fixed-SHA full matrixが5回連続strict PASSしました。
- 各Runで48/48 child、253/253 job、cleanup 42/42、AWS IoT / S3一時資源残留0、
  base資源保全、全host safe idleを確認しました。詳細は
  [Issue #140](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/issues/140)を参照してください。
- release tag pipeline [#11140](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/11140)は35/35 job successです。

## v202604.00-LTS-rx-1.0.0-saffti-1.3.0

### 追加・検証

- RX72N/EtherとRX65N/BG96のsoftware / TSIP 4環境で、SessionTicket対応LANBENCH対向の
  TLS 1.3 session resumptionと96-byte 0-RTT early dataを実機確認しました。
- 各環境は同一構成で5回確認済みです。代表実装はMR
  [!121](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/121)、
  [!122](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/122)、
  [!123](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/merge_requests/123)を参照してください。
- AWS IoT CoreはSessionTicketを発行しないため、AWS接続はTLS 1.3 full handshake、
  resumption / 0-RTTはLANBENCHで役割を分けています。

### 運用

- 負荷の高い回帰試験をnightly parentからfocused childへ展開し、board別resource groupと
  cross-project lockで実機シーケンスを直列化しました。

## v202604.00-LTS-rx-1.0.0-saffti-1.2.0

### 追加・改善

- RX72N/EtherとRX65N/BG96で、TSIP backend + TLS 1.3のMQTT、OTA、
  Fleet Provisioningを実機CIへ追加しました。
- OTAは更新前後、Fleet Provisioningはclaim / provisionedの両接続で、
  指定TLS versionをCIが確認します。
- TSIP key indexではないFleet生成鍵をsoftware DRBG / PKCS #11 fallbackで
  扱えるようにし、TSIP秘密鍵との責務を分離しました。

### 検証

- software / TSIP 4環境 × MQTT / OTA / Fleet Provisioning × TLS 1.2 / 1.3の
  24セルを5回確認しました。代表結果は
  [MQTT #6049](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/6049)、
  [OTA #6063](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/6063)、
  [Fleet #6076](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/pipelines/6076)です。
- このタグ時点ではTLS 1.3 session resumption / 0-RTTは未収録です。

## v202604.00-LTS-rx-1.0.0-saffti-1.1.0

### 追加

- RX72NとRX65N/BG96へTSIP application、UART `tsipprov`、runtime provisioning
  payloadを使うTLS backendを追加しました。
- 両ターゲットのsoftware TLSでAWS IoT TLS 1.3 MQTT / OTA / Fleet Provisioningを
  実機確認できるようにしました。
- 1本のnightly parentからfocused childを起動する実機matrixへ移行しました。

### 改善・修正

- BG96のPWRKEY / RESET_N、QIRD受信、OTA / Fleetの待ち時間を調整しました。
- boot loaderからapplicationへ渡す前のPLL状態を整理し、BSP初期化を安定化しました。
- RX72N TSIP transport headerの選択順、OTA欠落block復旧、Fleet生成鍵の保存、
  PKCS #11 RSA署名fallbackを修正しました。

### タグ時点の状態

- RX72N/EtherとRX65N/BG96のsoftware / TSIPでMQTT、OTA、Fleet Provisioningを確認済みです。
- software TLS 1.3は確認済み、TSIP + TLS 1.3は次タグで完了しました。

## v202604.00-LTS-rx-1.0.0-saffti-1.0.0

### 変更・追加

- 保守ベースをFreeRTOS 202604.00-LTS-rxへ更新しました。
- CK-RX65N V1 + Quectel BG96のapplication、dual-bank boot loader、credential provisioning、
  MQTT、OTA、Fleet Provisioningを標準セルラーリファレンスとして追加しました。
- RX72N EthernetとRX65N/BG96を同一repositoryのGitLab実機CIで検証できるようにしました。

### 改善

- BG96 OTAのresetをまたぐ観測とimage acceptance判定を安定化しました。
- RX72N / RX65Nのflash、provision、test、cleanupをboard別に直列化しました。

## v202406.01-LTS-rx-1.1.1-saffti-1.0.0

### 最初のsafftiリリース

- Renesas公式`v202406.04-LTS-rx-1.2.0`を基に、RX72N Envision Kit Ethernetの
  application、dual-bank boot loader、Smart Configurator出力を追加しました。
  1.2.0は[Issue #19](https://gitlab.saffti.jp/oss/import/github/renesas/iot-reference-rx/-/issues/19)で取り込み、
  タグ名の`v202406.01-LTS-rx-1.1.1`は取り込み前の基準版に由来します。
- headless build、RFP flash、credential provisioning、MQTT、OTA、Fleet Provisioningを
  RX72N実機Runnerから実行できるようにしました。
- RX72N 2 MiB dual-bank OTAの転送とflash処理を調整し、約26秒級を確認しました。
- UART観測、provisioning retry、OTA Job観測、memory配置、Runner選択の初期問題を修正しました。
