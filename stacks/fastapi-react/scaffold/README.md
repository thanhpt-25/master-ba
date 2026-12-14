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
cp .env.example .env   # DB_PASSWORD、JWT_SECRET（32文字以上）、ADMIN_PASSWORD を設定
docker compose up
```

ブラウザで http://localhost:5173 を開き、`ADMIN_LOGIN_ID` と `ADMIN_PASSWORD` でログインします。

## テスト

```bash
cd backend && pip install -r requirements-dev.txt -c constraints.txt
pytest tests/unit                              # 単体テスト
pytest tests/it                                # 結合テスト（DATABASE_URL と JWT_SECRET が必要）
cd frontend && npm ci && npm run test:unit     # 画面の単体テスト
```

テスト名の先頭にあるテストケース ID（例: `TC-UT-0045`）は、テスト仕様書の ID と対応しています。
