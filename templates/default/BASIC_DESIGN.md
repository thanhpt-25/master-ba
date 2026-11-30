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
| 4 | 機能一覧 | 機能の一覧 |
| 5 | 画面一覧 | 画面の一覧 |
| 6 | 画面遷移図 | 画面間の遷移 |
| 7 | インタフェース一覧 | 外部・内部インタフェースの一覧 |
| 8 | エンティティ一覧 | 業務データ（エンティティ）の一覧 |
| 9 | 項目定義 | 各項目の型・桁数・必須・仕様 |
| 10 | システム構成図・業務フロー | システム構成図、業務フロー図、ER図 |
| 11 | 結合テスト観点 | 結合テストで確認する観点 |
| 12 | トレーサビリティ | 各項目の上流・下流のトレースリンク |

## 機能一覧

<!-- rows items where="status=active,kind=function" empty="（該当する項目はありません。）" -->
| 機能ID | 名称 | 概要 | 詳細仕様 | 実現要件 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{$code}} | {{name}} | {{description}} | {{$details}} | {{realizes}} | {{item_id}} |
<!-- /rows -->

## 画面一覧

<!-- rows items where="status=active,kind=screen" empty="（該当する項目はありません。）" -->
| 画面ID | 名称 | 概要 | 詳細仕様 | 実現要件 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{$code}} | {{name}} | {{description}} | {{$details}} | {{realizes}} | {{item_id}} |
<!-- /rows -->

{{diagrams wireframe}}

## 画面遷移図

{{diagrams screen_flow empty="> （画面遷移図は別途添付）"}}

## インタフェース一覧

<!-- rows items where="status=active,kind=interface" empty="（該当する項目はありません。）" -->
| IF ID | 名称 | 概要 | 詳細仕様 | 実現要件 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{$code}} | {{name}} | {{description}} | {{$details}} | {{realizes}} | {{item_id}} |
<!-- /rows -->

## エンティティ一覧

<!-- rows items where="status=active,kind=data_entity" empty="（該当する項目はありません。）" -->
| エンティティID | 名称 | 概要 | 詳細仕様 | 実現要件 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{$code}} | {{name}} | {{description}} | {{$details}} | {{realizes}} | {{item_id}} |
<!-- /rows -->

## 項目定義

> 画面項目・IF項目・エンティティ項目の定義です。

<!-- rows $fields empty="（該当する項目はありません。）" -->
| 項目ID | 名称 | No. | 項目名 | 区分 | 型 | 桁数 | 必須 | 仕様・備考 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| {{code}} | {{item_name}} | {{no}} | {{name}} | {{role}} | {{data_type}} | {{length}} | {{required}} | {{rule}} |
<!-- /rows -->

## システム構成図・業務フロー

{{diagrams sequence,er,system empty="> （図は別途添付）"}}

## 結合テスト観点

{{section it_viewpoints}}

{{sources it_viewpoints}}

## トレーサビリティ

> 上流・下流はトレースリンクから自動作成しています。

<!-- rows $trace empty="（該当する項目はありません。）" -->
| 項目ID | 名称 | 上流 | 下流 | 管理ID |
| --- | --- | --- | --- | --- |
| {{code}} | {{name}} | {{upstream}} | {{downstream}} | {{item}} |
<!-- /rows -->

{{trace_diagram}}
