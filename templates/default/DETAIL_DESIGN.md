---
document: {{$document.id}}
type: {{$document.type}}
version: {{$document.version}}
status: {{$document.status}}
title: {{$document.title}}
---

# {{$document.title}}

| 項目 | 内容 |
| --- | --- |
| システム名 | {{$project.name}} |
| 顧客名 | {{$project.company}} |
| 文書番号 | {{$document.id}} |
| 版数 | {{$document.version_label}} |
| 状態 | {{$document.status|doc_status}} |
| 機密区分 | {{$document.classification}} |
| 発行元 | {{$document.publisher}} |
| 作成日 | {{$document.created_on}} |
| 最終更新日 | {{$document.updated_on}} |
| 作成者 | {{$document.author}} |
| 承認者 | {{$document.approver}} |
| 承認日 | {{$document.approved_on}} |

## 改訂履歴

<!-- rows $revisions empty="（該当する項目はありません。）" -->
| 版数 | 改訂日 | 改訂箇所 | 改訂内容 | 改訂理由 | 作成者 | 承認者 |
| --- | --- | --- | --- | --- | --- | --- |
| {{version_label}} | {{date}} | {{changed_sheets}} | {{summary}} | {{reason}} | {{author}} | {{approver}} |
<!-- /rows -->

## 目次

| No. | シート名 | 記載内容 |
| --- | --- | --- |
| 1 | 表紙 | 文書名、版数、承認欄 |
| 2 | 改訂履歴 | 版ごとの改訂日、改訂箇所、改訂内容、改訂理由 |
| 3 | 目次 | 本書の構成 |
| 4 | 概要 | システム概要と詳細設計の方針 |
| 5 | モジュール一覧 | モジュールの一覧と仕様 |
| 6 | 処理一覧 | 処理と処理フロー |
| 7 | テーブル定義 | テーブルの定義 |
| 8 | API定義 | API・インタフェースの定義 |
| 9 | 項目定義 | 各項目の型・桁数・必須・仕様 |
| 10 | トレーサビリティ | 各項目の上流・下流のトレースリンク |

## 概要

{{section system_overview}}

{{sources system_overview}}

## モジュール一覧

<!-- rows items where="status=active,kind=module" empty="（該当する項目はありません。）" -->
| モジュールID | 名称 | 仕様 | 詳細仕様 | 詳細化元 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{$code}} | {{name}} | {{spec}} | {{$details}} | {{refines}} | {{item_id}} |
<!-- /rows -->

## 処理一覧

<!-- rows items where="status=active,kind=processing_step" empty="（該当する項目はありません。）" -->
| 処理ID | 名称 | 仕様 | 詳細仕様 | 詳細化元 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{$code}} | {{name}} | {{spec}} | {{$details}} | {{refines}} | {{item_id}} |
<!-- /rows -->

{{diagrams sequence,flow}}

## テーブル定義

<!-- rows items where="status=active,kind=db_table" empty="（該当する項目はありません。）" -->
| テーブルID | 名称 | 仕様 | 詳細仕様 | 詳細化元 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{$code}} | {{name}} | {{spec}} | {{$details}} | {{refines}} | {{item_id}} |
<!-- /rows -->

{{diagrams er}}

## API定義

<!-- rows items where="status=active,kind=api" empty="（該当する項目はありません。）" -->
| API ID | 名称 | 仕様 | 詳細仕様 | 詳細化元 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{$code}} | {{name}} | {{spec}} | {{$details}} | {{refines}} | {{item_id}} |
<!-- /rows -->

## 項目定義

> テーブル列・API項目の定義です。

<!-- rows $fields empty="（該当する項目はありません。）" -->
| 項目ID | 名称 | No. | 項目名 | 区分 | 型 | 桁数 | 必須 | 仕様・備考 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| {{code}} | {{item_name}} | {{no}} | {{name}} | {{role}} | {{data_type}} | {{length}} | {{required}} | {{rule}} |
<!-- /rows -->

## トレーサビリティ

> 上流・下流はトレースリンクから自動作成しています。

<!-- rows $trace empty="（該当する項目はありません。）" -->
| 項目ID | 名称 | 上流 | 下流 | 管理ID |
| --- | --- | --- | --- | --- |
| {{code}} | {{name}} | {{upstream}} | {{downstream}} | {{item}} |
<!-- /rows -->

{{trace_diagram}}
