# MQTT（AWS IoT Core への接続）の実装仕様

[[_TOC_]]

この文書は、[機能仕様書](../architecture.md#2-機能と実装仕様書)の機能「AWS IoT Core への接続」の実装仕様書です。仕様書キーは `MQTT` で、試験は `IREF-MQTT-001`〜`IREF-MQTT-005` です（[試験仕様](../test-specification.md)）。

## 1. 決まり

| 番号 | 決まり | 対象 |
|---|---|---|
| 1 | 基板の通信路（Ethernet・Cellular・Wi-Fi）を確立し、IP で通信できる状態にする | 全基板 |
| 2 | 接続先（AWS IoT Core の endpoint）へ、要求した版（TLS 1.2 か 1.3）で TLS の handshake をする。ほかの版でつながない（[共通の決まり](../architecture.md#22-機能に共通の決まり)） | 全基板 |
| 3 | 基板の証明書と鍵で、MQTT の接続をする | 全基板 |
| 4 | topic を購読する | 全基板 |
| 5 | topic へ publish する | 全基板 |
| 6 | AWS IoT から届いた publish を受け取る | 全基板 |
| 7 | 本物と確認できないサーバ（証明書の名前が違う、ルート CA が違う）への接続を中止する | 全基板 |
| 8 | TSIP の構成では、TLS の秘密鍵を平文で基板へ送らない。TSIP 用に包んだ鍵を、基板の固定の証明書と組で送る | 全基板の TSIP |
| 9 | 通信路（Ethernet のリンク、Wi-Fi のアクセスポイントとの接続、携帯網への接続）が切れて戻った時は、IP アドレスを取り直し、AWS IoT Core に接続し直す | 全基板 |
| 10 | DHCP サーバの応答が無い時は、固定の IP アドレスを使いながら、応答があるまで DHCP を試す。応答があれば、そのアドレスに切り替えて接続し直す | RX72N、RX671 |
| 11 | DHCP のリースを更新できない時は、期限まで今の IP アドレスを使い、更新を繰り返す | RX72N、RX671 |
| 12 | 起動の時にアクセスポイントか携帯網に接続できなくても、再起動せずに接続を試し続ける | RX671、RX65N |
| 13 | サーバに切断された時や接続を断られた時は、間隔を延ばしながら接続し直す | 全基板 |

## 2. 共通の流れ

1. 認証情報（接続先、thing の名前、証明書、鍵）を基板に入れる。入れ方は 3 節。
2. アプリを起動する（boot loader が署名を確かめて起動する。[起動シーケンス](../architecture.md#5-起動シーケンス)）。
3. 通信路を確立する（決まり 1）。
4. MQTT agent（`CP-10`）が、TLS（`CP-06` か `CP-07`）で AWS IoT Core につなぎ、MQTT の接続をする（決まり 2・3）。
5. PubSub の demo（`CP-11`）が、購読と publish をし、戻ってきた publish を受け取る（決まり 4〜6）。OTA の demo（`CP-12`）も同じ接続で job の topic を購読する。
6. 接続が切れると、MQTT agent がすぐに接続し直す。失敗した時は、待ってから次の接続を試す。待ち時間は 0 から上限までの乱数で、上限は 500 ミリ秒から始まり、失敗のたびに 2 倍にして、5 秒まで延ばす。回数の上限は無い（決まり 13。`mqtt_agent_task.c` の `RETRY_BACKOFF_BASE_MS`・`RETRY_MAX_BACKOFF_DELAY_MS`）。再接続の後は、購読もやり直す。
   サーバが切断を知らせる packet（DISCONNECT）を受け取った時も、接続が切れたと判断する。coreMQTT-Agent はこの packet では切断と判断しないため、`prvMQTTEventCallback()` でエラーにする。

## 3. 基板ごとの流れ

### 3.1 RX72N Envision Kit（Ethernet）

- アプリ: `aws_ether_rx72n_envision_kit`（software）、`aws_ether_rx72n_envision_kit_tsip`（TSIP）。`demo_config.h` で OTA の demo と、複数の TLS 接続の demo（`ENABLE_MULTI_TLS_DEMO`）が有効です。
- 認証情報: アプリの起動直後の UART の CLI（`conf set`・`conf commit`）で、thing の名前、接続先、証明書を入れる。software は秘密鍵も CLI で入れる。TSIP は秘密鍵を送らず、包んだ鍵を `tsipprov` で送る（決まり 8）。
- 通信路: FreeRTOS+TCP と `r_ether_rx`。DHCP で address を得る。
- MQTT: PubSub の demo は 2 つの task で、topic `pubsub_demo/<thing の名前>/task_<番号>` を購読し、同じ topic へ 2 秒ごとに publish する（各 task 10 回。`Demos/SimplePubSub/simple_pub_sub_task.c`）。OTA の demo が、`$aws/things/` で始まる job の topic の publish を受け取る。
- 複数の TLS 接続の demo も TLS の接続を張ります。その接続も、決まり 2 の版の決まりに従います。

- 切断からの回復（決まり 9）: リンクは、フレームの受信が 1 秒途切れるたびに確認する（`ipconfigPHY_LS_HIGH_CHECK_TIME_MS`。既定は 15 秒）。既定の値では、別の LAN へのケーブルの短時間の差し替えを検出できないためである。切断を検出すると `FreeRTOS_NetworkDown()` を呼び、DNS の記録を消す（`freertos_ip_hook.c`）。MQTT agent は、IP が変わる前の接続での送受信をエラーにして接続を閉じ、DHCP が終わるのを待ってから接続し直す（`Demos/mqtt_agent/mqtt_agent_task.c`）。
- DHCP の応答が無い時（決まり 10）: 最初の要求から約 31 秒で、`FreeRTOSConfig.h` の固定の IP アドレス（既定は 192.168.10.114）を使い始める。その後も約 60 秒ごとに DHCP を試す（`ipconfigDHCP_RETRY_PERIOD_MS`）。応答があると、切断の event を出してから DHCP のアドレスに切り替える。MQTT agent は、決まり 9 と同じ処理で接続し直す。
- リースの更新（決まり 11）: リースの期間の半分で更新を要求する。応答が無ければ、残りの期間の半分ごとに（60 秒より短くはしない）要求を繰り返す。期限になるか、サーバが更新を拒否すると、切断の event を出して IP アドレスを取り直す。
- DHCP の処理は、FreeRTOS-Plus-TCP の fork（`FreeRTOS_DHCP.c`）にある。

### 3.2 CK-RX65N V1（BG96 の Cellular）

- アプリ: `aws_bg96_ck_rx65n`（software）、`aws_bg96_ck_rx65n_tsip`（TSIP）。OTA の demo が有効です。
- 認証情報: UART の CLI で、Cellular の APN と、接続先・thing の名前・証明書を入れる（[`tools/bg96_bootloader_integration.py`](../../tools/bg96_bootloader_integration.py)）。software は試験ごとの thing と証明書、TSIP は基板に固定の thing と証明書を使い、包んだ鍵を `tsipprov` で送る（決まり 8）。
- 通信路: `r_cellular` の BG96 対応 fork で、携帯網につなぐ（[RX65N の Cellular](cellular/rx65n-cellular.md)）。
- MQTT: PubSub の demo は RX72N と同じ。
- 切断からの回復（決まり 9・12）: サーバへの接続のたびに、携帯網への接続を確かめ、切れていれば接続し直す（`sockets_wrapper.c` の `TCP_Sockets_Connect()`）。起動の時に接続できなかった場合も、MQTT agent が接続を試し続ける。
- 携帯網がデータの接続（PDP コンテキスト）だけを切ると、モジュールの登録は残るため、ドライバーは接続中と判断する。サーバへの接続が 5 回続けて失敗したら、モジュールを起動し直す（`USER_CONNECT_FAILURE_TRIES`）。
- MQTT agent は、keep-alive の応答が無いことで切断に気付く。実機の試験では約 50 秒かかった。

### 3.3 EK-RX671（Type 1YN の Wi-Fi）

- アプリ: MQTT 専用の build を持たない。OTA 用の成果物一式（provisioner、boot loader、基準のアプリ）を使う（[OTA の実装仕様](ota.md)）。software は `aws_wifi_rx671_ek`、TSIP は `aws_wifi_rx671_ek_tsip`。
- 認証情報: provisioner の CLI で、Wi-Fi の情報、接続先、基板に固定の thing と証明書、署名者の公開鍵を入れる。software は秘密鍵も CLI で入れ、TSIP は包んだ鍵を `tsipprov` で送る（決まり 8）。そのあと、基準のアプリを UART で boot loader へ送る。
- 通信路: SDIO で Type 1YN を起動し、WHD でアクセスポイントに join し、FreeRTOS+TCP を起動する。
- MQTT: PubSub の demo は RX72N と同じ処理で、task を 1 つだけ、QoS 1 で起動する（`src/aws_wifi_rx671_ek.c`）。RAM の余裕が少ないので、スタックは 1,024 ワードとし、調査用の ping の task をこのアプリでは起動しない。
- 切断からの回復（決まり 9・12）: `main_task` が、アクセスポイントとの接続を 1 秒ごとに確認する。切れていれば、`FreeRTOS_NetworkDown()` を呼んでから接続し直す（`src/whd_bringup.c` の `whd_bringup_rejoin()`）。アクセスポイントが見つからない時は、1 回の試行に約 7 秒かかり、その 1 秒後にもう一度試す。回数の上限は無い。接続すると、IP タスクが 3 秒以内に DHCP を始める。その後の処理は RX72N と同じである。
- パスフレーズは、接続のたびに data flash から読み、接続の処理が終わると RAM から消去する。
- アクセスポイントが停止した時は、無線モジュールが切断を知らせるまで、接続中のままに見える。同じモジュールを使う openai-live では、約 25 秒かかった（[記録](https://gitlab.saffti.jp/oss/experiment/embedded/mcu/renesas/rx/example/rx72n_envision_kit/openai-live/openai-live/-/blob/main/docs/design/wifi.md)）。
- DHCP の応答が無い時とリースの更新（決まり 10・11）: RX72N と同じ設定と処理を使う。MQTT agent は、DHCP で IP アドレスを取得してから起動する。

## 4. UART に出す行

試験の合否は、次の行で決めます（[試験仕様](../test-specification.md#合否の基準)）。行の文字列を変える時は、この表と試験のスクリプトを同じ MR で直します。

| 決まり | 行の文字列 | 出す基板 | ログの出力元 |
|---|---|---|---|
| 1 | `IP Address:` | RX72N | network が利用可能になった時の hook（`Common/FreeRTOS_common/network_support/onchip_rx_ether/freertos_ip_hook.c`） |
| 1 | `whd_wifi_join=00000000`、`WHD bring-up done`、`FreeRTOS+TCP network up` | RX671 | `src/whd_bringup.c`、`src/freertos_tcp_hooks.c` |
| 2 | `TLS handshake successful: version <版>` | 全基板 | `transport_mbedtls_pkcs11.c`、`transport_mbedtls_pkcs11_with_tsip.c` |
| 3 | `Successfully connected to MQTT broker.` | RX671 | `Demos/mqtt_agent/mqtt_agent_task.c` |
| 4 | `Successfully subscribed to topic` | 全基板 | PubSub の demo |
| 5 | `Successfully sent QoS` | 全基板 | PubSub の demo |
| 6 | `Received incoming publish message Task ` | 全基板 | PubSub の demo |
| 7 | `Server certificate verify flags=0x00000004:`、`Server certificate verify flags=0x00000008:`、`Failed to RootCA certificate verification` | 全基板 | `transport_mbedtls_pkcs11.c`、`transport_mbedtls_pkcs11_with_tsip.c` |
| 13 | `Retrying connection in <待ち時間> ms`、`Successfully connected to MQTT broker.` | 全基板 | `Demos/mqtt_agent/mqtt_agent_task.c` |

## 5. 決まりと試験の対応

| 決まり | 確かめるテスト番号 | 試験対象外の項目 |
|---|---|---|
| 1 | `IREF-MQTT-001`〜`004` | RX65N は通信路の確立を示す行の代わりに MQTT の行で判定する |
| 2 | `IREF-MQTT-001`〜`004` | 版の指定と食い違う接続を、相手が拒む事 |
| 3 | `IREF-MQTT-001`〜`004` | RX72N・RX65N は接続の行を見ず、購読・publish の行で代える |
| 4 | `IREF-MQTT-001`〜`004` | — |
| 5 | `IREF-MQTT-001`〜`004` | — |
| 6 | `IREF-MQTT-001`〜`004` | 受け取った中身と、送った中身の比較 |
| 7 | `IREF-MQTT-001`〜`004` | RX65N の TLS 1.3 での、証明書の名前が違うサーバ |
| 8 | `IREF-MQTT-003`・`004` | CI のスクリプトが平文の鍵を送らない事で守る。基板の側で平文の鍵を拒む事は見ない |
| 9・12 | `IREF-MQTT-005` | 別の LAN への、実際のケーブルの差し替え。本物のアクセスポイントの停止と圏外。登録を残したままの PDP コンテキストの切断（モジュールを起動し直す処理は、単体試験で確認する） |
| 10・11 | `IREF-MQTT-005`、FreeRTOS-Plus-TCP の fork の単体試験 `FreeRTOS_DHCP_DiffConfig` | DHCP サーバの実際の停止。サーバが更新を拒否した時は、単体試験だけで確認する |
| 13 | `IREF-MQTT-001`〜`004`、単体試験 [`test_rxci_mqtt_disconnect.py`](../../tools/ci/test_rxci_mqtt_disconnect.py) | 再接続の後の購読と送受信は、`IREF-MQTT-005` で確認する |

## 6. 確かめていない事

- RX671 の TSIP で、OTA の設定をすべて入れたまま、ルート CA を基板に保存した時の動作。データフラッシュ（8 KiB、64 ブロック）は、TSIP の鍵と証明書で 57〜60 ブロックを使い、ルート CA（約 1 KB）が入らない（同じ大きさのファイルで littlefs を PC で動かした結果）。試験では、アプリに組み込んだルート CA を使う。ルート CA が違うサーバの確認では、代わりに署名者の証明書を保存しない。
- RX72N の複数の TLS 接続の demo の、接続の結果（`ENABLE_MULTI_TLS_DEMO`）は、合否に使っていません。
