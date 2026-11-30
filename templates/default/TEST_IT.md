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
| 4 | テスト項目表 | テストケースと実施結果の記入欄 |
| 5 | 消化状況 | 判定別の件数と比率（自動集計） |
| 6 | 除外項目 | テスト対象外とした項目と理由 |

## テスト項目表

> 実施予定日・実施日・実施者・判定・不具合No.・備考は手入力欄です（再出力すると消えます）。

<!-- rows items where="status=active" empty="（該当する項目はありません。）" -->
| テスト項番 | 大項目 | 前提条件 | テストデータ | 確認手順 | 期待結果 | 確認対象 | 管理ID |
| --- | --- | --- | --- | --- | --- | --- | --- |
| {{test_id}} | {{$verifies_name}} | {{precondition}} | {{input}} | {{steps}} | {{expected}} | {{verifies}} | {{item_id}} |
<!-- /rows -->

## 消化状況

| 判定 | 件数 |
| --- | --- |
| OK | 0 |
| NG | 0 |
| 保留 | 0 |
| 対象外 | 0 |
| 未実施 | {{$cases.count}} |
| 合計 | {{$cases.count}} |

## 除外項目

<!-- rows $exclusions empty="（該当する項目はありません。）" -->
| 対象項目 | 除外理由 |
| --- | --- |
| {{item_ref}} | {{reason}} |
<!-- /rows -->
