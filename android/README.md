# Knowledge Hub 手機 App

Android 1.0.10 調整了桌面藍色書頁的留白，圓形與主題圖示都能顯示完整書頁。

冷啟動會開啟今日清單。點文章標題或整列文字，會先顯示這個版本已載入的節錄或速讀摘要，接著進入完整文章。首次讀到尚無即時教學的文章時，App 會打開可讀的原文。之前保存的筆記、段落和指定引文優先顯示。[開啟 Knowledge Hub](https://momonong.me/knowledge/)

用原生導覽的「今日」、「接續」和「知識庫」切換閱讀區。較窄的視窗使用底列，寬視窗或高度較低的橫向視窗使用側欄。文章左上角可回到來源清單，系統返回鍵可回到上一頁。網路中斷時，點「重試連線」可重新開啟該頁。

點右上角「管理」右邊的下載箭頭會開啟 Android 更新彈窗。關閉彈窗可繼續閱讀原來的段落。若下載需要登入，點「在 App 內登入」，完成後回到更新彈窗，再依 Android 提示安裝。舊版裝置有收藏時，彈窗內也可選「匯出舊收藏」，透過 Android 檔案選擇器儲存 HTML。首次安裝可從 Momonong 服務頁的 Knowledge Hub 詳情進入下載點。[服務頁](https://momonong.me/#services) · [Android 下載點](https://momonong.me/knowledge/knowledge-hub.apk)

## 通行密鑰與信任裝置

支援 WebAuthn 的 Android System WebView 會以第一方 App 模式呼叫 Android Credential Manager。讀者從網頁按鈕啟動驗證，密碼登入也可隨時使用。App 進入背景時會寫入網站的持久 Cookie。切回仍在執行的 App 可繼續閱讀；重新啟動後可從「接續」找回同版文章。站主管理頁從 App 點選時會先確認，再用系統瀏覽器開啟。[Android WebView 登入指南](https://developer.android.com/identity/sign-in/credential-manager-webview)

發行時，將 Android 發行憑證的 Digital Asset Links 宣告合併到 `momonong.me` 根網域的 `/.well-known/assetlinks.json` 陣列，保留該網域已有的所有宣告。如果相同套件、憑證與關聯已存在，沿用該筆。檔案需允許未登入的 HTTPS 請求直接取得，回應 HTTP 200 與 `Content-Type: application/json`。[發行宣告](assetlinks.release-entry.json) · [Digital Asset Links 要求](https://developer.android.com/identity/credential-manager/prerequisites)

以正式套件名稱和發行憑證查詢 Google Digital Asset Links API，確認 `delegate_permission/common.get_login_creds` 和 `delegate_permission/common.handle_all_urls` 各自回傳 `linked: true`。部分 Android 憑證提供者會以後者核對建立通行金鑰的網域。[Google 通行金鑰跨平台設定](https://codelabs.developers.google.com/seamless-credential-sharing)

通行密鑰驗收需使用與測試網域的 Digital Asset Links 相符的簽署憑證，並在具備螢幕鎖與通行密鑰提供者的 Android 手機上執行。驗收包括註冊、驗證、重新開啟 App 後從「接續」找回原文章、撤銷信任後重新驗證，以及較舊 WebView 的密碼登入。正式網域的候選宣告僅涵蓋發行憑證。

## 建置與驗證

最低支援 Android 8.0（API 26）。以 JDK 17、Android SDK 37 與 Build Tools 37.0.0 在此目錄執行。

```bash
./gradlew testDebugUnitTest lintRelease assembleDebug
```

從專案根目錄可用 Playwright 與 Chromium 檢查登入、文章與返回動線。

```bash
python3 -B android/checks/site_fixture.py | node android/checks/verify_site_reader.cjs
```

發行 APK 使用既有套件名稱 `com.momonong.knowledgehub`。將原簽署目錄提供給建置腳本以產生可覆蓋更新的 APK。成品和更新資訊位於 `build/knowledge-hub-android.apk` 和 `build/android-release.json`。

```bash
KNOWLEDGE_HUB_SIGNING_DIR=/path/to/private/signing ./build.sh
```

## 工作站 USB 試用包

「Knowledge Hub 試用」的套件為 `com.momonong.knowledgehub.preview`，可同時安裝正式 App。試用包連到裝置上的 `http://127.0.0.1:18764/`，由 USB 的 ADB 反向連線轉到工作站的隔離服務。試用資料會寫到工作站的試用庫。

準備一份包含已保存簡報的獨立測試庫，在專案根目錄啟動試用服務，並將命令中的資料庫路徑換為副本位置。

```bash
python3.12 -B -m knowledge_hub --db .local/preview.sqlite3 --port 18764 --cached-only --quiet
```

用 USB 接上 Android，於手機開啟 USB 偵錯並確認電腦授權。從 `adb devices` 取得裝置序號，將下方的 `DEVICE_SERIAL` 與 APK 路徑換為實際值。

```bash
adb devices
adb -s DEVICE_SERIAL install /path/to/knowledge-hub-mvp.apk
adb -s DEVICE_SERIAL reverse tcp:18764 tcp:18764
```

打開「Knowledge Hub 試用」。如有重新插拔 USB，重新執行 `reverse`，再從 App 點「重試連線」。可用 `adb -s DEVICE_SERIAL reverse --remove tcp:18764` 結束連線。

要重建試用包，準備專用 PKCS#12 金鑰 `mvp.p12`（別名 `knowledge-hub-mvp`）與僅建置者可讀的 `mvp-password` 檔案。不在 Git 保存兩者。沿用同一支試用金鑰可更新先前安裝的試用包。

```bash
KNOWLEDGE_HUB_MVP_SIGNING_DIR=/path/to/private/mvp-signing ./build-mvp.sh testMvpUnitTest
```

產物位於 `build/knowledge-hub-mvp.apk`。
