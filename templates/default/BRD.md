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
| 4 | 背景・目的 | 業務の背景と本件の目的 |
| 5 | 業務要件一覧 | 業務要件の一覧 |
| 6 | システム化の範囲 | システム化の対象とする業務要件 |
| 7 | 対象外業務 | システム化の対象外とする業務要件 |
| 8 | 前提条件・制約事項 | 前提条件と制約事項 |
| 9 | 未決事項 | 顧客に確認中の事項 |
| 10 | トレーサビリティ | 各項目の上流・下流のトレースリンク |

## 背景・目的

{{section background}}

{{sources background}}

## 業務要件一覧

<!-- rows items where="status=active" empty="（該当する項目はありません。）" -->
| 要件ID | 要件名 | 要件内容 | 対象区分 | 出典 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{requirement_id}} | {{title}} | {{description}} | {{scope|scope}} | {{source_ref}} | {{item_id}} |
<!-- /rows -->

## システム化の範囲

<!-- rows items where="status=active,scope=in" empty="（該当する項目はありません。）" -->
| 要件ID | 要件名 | 要件内容 | 対象区分 | 出典 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{requirement_id}} | {{title}} | {{description}} | {{scope|scope}} | {{source_ref}} | {{item_id}} |
<!-- /rows -->

## 対象外業務

<!-- rows items where="status=active,scope=out" empty="（該当する項目はありません。）" -->
| 要件ID | 要件名 | 要件内容 | 対象区分 | 出典 | 管理ID |
| --- | --- | --- | --- | --- | --- |
| {{requirement_id}} | {{title}} | {{description}} | {{scope|scope}} | {{source_ref}} | {{item_id}} |
<!-- /rows -->

## 前提条件・制約事項

{{section constraints}}

{{sources constraints}}

## 未決事項

> 顧客への確認が必要な事項です。回答は QA管理表 と変更管理台帳 に記録されます。

<!-- rows $questions empty="（該当する項目はありません。）" -->
| QA番号 | 内容 | 参照箇所 | 起票日 | 状態 |
| --- | --- | --- | --- | --- |
| {{id}} | {{text}} | {{refs}} | {{asked_on}} | {{status|question_status}} |
<!-- /rows -->

## トレーサビリティ

> 上流・下流はトレースリンクから自動作成しています。

<!-- rows $trace empty="（該当する項目はありません。）" -->
| 項目ID | 名称 | 上流 | 下流 | 管理ID |
| --- | --- | --- | --- | --- |
| {{code}} | {{name}} | {{upstream}} | {{downstream}} | {{item}} |
<!-- /rows -->

{{trace_diagram}}
