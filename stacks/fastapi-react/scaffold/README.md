# 業務システム（MasterBA 生成）

MasterBA の製造フェーズで生成したシステムです。設計書（基本設計書・詳細設計書）とテスト仕様書（単体・結合・システム）から、DDD と TDD に沿って作られています。

## 構成

| フォルダ | 内容 |
|---|---|
| `backend/` | FastAPI（Python 3.12）+ SQLAlchemy 2 + PostgreSQL。`app/<境界づけられたコンテキスト>/{domain,application,infrastructure,interface}` |
| `frontend/` | React + Vite + TypeScript |
| `e2e/` | システムテスト（Playwright） |

`domain` 層はほかの層やフレームワークに依存しません。各ファイルの先頭の `@trace` コメントに、実装した設計項目の ID が書かれています。

## 起動

```bash
cp .env.example .env   # 値が空の行をすべて設定（JWT_SECRET は32文字以上）
docker compose up
```

ブラウザで http://localhost:5173 を開き、`ADMIN_LOGIN_ID` と `ADMIN_PASSWORD` でログインします。

- 画面は役割（ロール）ごとに使える範囲が決まっています。管理者で開けない画面は、その業務を担当する役割のアカウントで開きます。
- 起動時に作られる役割別のアカウントがある場合、そのパスワードの設定も `.env.example` に並んでいます。ログイン ID と役割は設計書に書かれています。

## データベースの更新

テーブルは `backend/migrations/` のマイグレーションで作られます。アプリケーションは起動時に未適用のものを適用するため、新しい版に入れ替えて起動すればデータベースも更新されます。更新の前にはバックアップを取ってください。

- データが残っている列や表を削除する変更は、起動時に止まり、対象の名前を表示します。データを保存したうえで、`.env` に `PGOPTIONS=-c app.allow_data_loss=true` を書いて一度だけ起動し、その後この行を消してください。
- マイグレーションができる前の版で作ったデータベースには、適用の記録がありません。その場合は空のデータベースから始めてください。

## テスト

```bash
cd backend && pip install -r requirements-dev.txt -c constraints.txt
pytest tests/unit                              # 単体テスト
pytest tests/it                                # 結合テスト（DATABASE_URL と JWT_SECRET が必要）
cd frontend && npm ci && npm run test:unit     # 画面の単体テスト
```

テスト名の先頭にあるテストケース ID（例: `TC-UT-0045`）は、テスト仕様書の ID と対応しています。
