# ぶいつべ（VTube）

VTuberのYouTube動画・ライブ配信を細かく検索できるWebアプリです。

公開URL: https://natsu0709.github.io/VTube/
GitHub Pages で画面を公開し、GitHub Actions が1時間ごとにYouTube Data APIからデータを集めます。

## 中身

| ファイル | 役割 |
|---|---|
| `index.html` | 画面。`data/videos.json` があれば本物、なければサンプルを表示 |
| `collector/collect.py` | データ集めのスクリプト（APIだけを使用、RSS・スクレイピングなし） |
| `.github/workflows/collect.yml` | 1時間ごとに collect.py を動かして data/ をコミット |
| `data/seed_channels.json` | 最初に登録したいチャンネルIDの一覧（`["UC...","UC..."]`） |
| `data/manual.json` | 手動の上書き（下の例を参照） |

## はじめかた

1. このフォルダを GitHub の公開リポジトリにする
2. Google Cloud でプロジェクトを作り「YouTube Data API v3」を有効にして APIキーを作る
   - キーの「APIの制限」で YouTube Data API v3 だけに絞っておく
3. リポジトリの Settings → Secrets and variables → Actions に `YT_API_KEY` という名前でキーを登録
   - **キーは絶対に index.html やコードに書かないこと**
4. Settings → Pages で「main ブランチ / ルート」を公開
5. Actions タブ → collect → Run workflow で1回手動実行して動作確認

## 上限（クォータ）の調整

`collector/collect.py` の `CFG` で調整します。

- `units_per_run`: 1回の実行で使うユニット（初期値380 × 24回 ≒ 9,100/日）
- `search_cost`: Google Cloud のクォータ画面で search.list が「1回100ユニット」か「専用枠」かを確認して合わせる
- チャンネルが増えて足りなくなったら、YouTube の監査（Audit and Quota Extension Form）で上限アップを申請

## manual.json の書き方

```json
{
  "UCxxxxxxxx": {"include": true, "gender": "女性", "agency": "事務所名"},
  "UCyyyyyyyy": {"exclude": true}
}
```

- `include`: 「VTuber」と書いていないチャンネルも登録する
- `gender` / `agency`: 自動判定を上書き（性別は「キャラクターとしての設定」）
- `exclude`: 切り抜きチャンネルや、掲載をやめてほしいと連絡があったチャンネルを外す

## 規約まわりで守っていること

- 統計データは28日で削除、7日ごとに取り直し（30日ルール対策）
- 削除・非公開になった動画は次の更新で消える
- サムネはYouTubeの画像URLをそのまま表示（保存・加工しない）
- フッターに提供元・YouTube利用規約・Googleプライバシーポリシーへのリンク

## 公開前にやること

- [ ] フッターの「ここに公式ロゴ」を、YouTube ブランディングガイドラインに沿った公式ロゴに差し替え
- [ ] 名前（ぶいつべ／ぶいちゅーぶ！）をブランディングガイドラインと商標（J-PlatPat）で確認
- [ ] 利用規約・プライバシーポリシーの下書きを仕上げる、運営の連絡先を書く
- [ ] リクエスト・報告フォームの送信先（Googleフォームや Firebase）をつなぐ
- [ ] 特集「今週デビューした新人VTuber」の紹介文を書く（今は自動の定型文）
