# Expense claims system: request for development

## 1. Background

We are a consulting company of about 120 staff with offices in Osaka and Fukuoka.
Staff pay business expenses themselves and claim them back with a spreadsheet and paper receipts.
Managers approve the claims by signing the printout, and the accounting team types every approved claim into the accounting system by hand.
Claims are often late, receipts get lost, and accounting spends about three days a month on the work.
We want a web system where staff submit claims with receipt images, managers approve them, and accounting pays them and exports them.

## 2. Users

The users are staff, managers, the accounting team and system administrators.
A manager is also a member of staff and submits claims of their own.
Every user signs in with the company's existing accounts; no separate password is kept in the new system.

## 3. Submitting a claim

A member of staff creates a claim for one month and adds one line per expense.
Each line has the date, the category, the amount in yen, the tax rate, a short purpose and the client project if there is one.
The categories are train and bus fares, taxi, hotel, meals with clients, office supplies and other.
Each line except train and bus fares must have a receipt image attached, in JPEG, PNG or PDF, of at most 10 MB.
Train and bus fares are entered as a route, from station and to station, and the fare is entered by hand.
A taxi line needs the reason for taking a taxi.
A meal with clients needs the names of the client company and the number of people, and may not exceed 10,000 yen per person.
A hotel line may not exceed 12,000 yen per night in Tokyo and 10,000 yen per night elsewhere.
Staff can save a claim as a draft and submit it later.
A claim for a month must be submitted by the 10th of the following month; a later claim needs a reason.
Staff can see the state of each of their claims: draft, submitted, returned, approved, paid.

## 4. Approval

A claim goes to the submitter's manager for approval.
A claim of 100,000 yen or more also needs the approval of the head of the office after the manager.
The approver can approve the claim, or return it with a comment saying what to correct.
A returned claim goes back to the submitter, who corrects it and submits it again.
An approver cannot approve their own claim; the claim of a manager goes to the head of the office.
When a manager is away, the manager can name another manager to approve for a period.
Approvers get an email when a claim waits for them, and a reminder when it has waited for 3 working days.

## 5. Accounting and payment

The accounting team sees every approved claim and checks the receipts.
Accounting can return an approved claim to the submitter when a receipt does not match.
Approved claims are paid with the salary: accounting closes the claims of a month on the 20th, and the closed claims are paid on the 25th.
Accounting exports the closed claims of a month as a CSV file in the format of the accounting system, one row per line, with the account code of the category.
The account code of each category is kept by accounting in the system and can be changed.
Once exported, a claim cannot be changed any more.

## 6. Reports

Managers can see the claims of their team by month and by category.
Accounting can see the total per office, per category and per client project for any period, and download it as CSV.

## 7. Non-functional requirements

The system runs in a web browser on PCs and smartphones; staff often photograph receipts with a phone.
Pages respond within 2 seconds for up to 100 users at the same time.
The system is available on working days from 7:00 to 23:00; a short stop for maintenance is allowed at night.
Receipt images and claims are kept for 7 years, as the tax law requires.
Every change of a claim is recorded with the user and the time, and accounting can look at the history.
Data is backed up every day, and a failure may lose at most one day of data.

## 8. Out of scope

Advances paid before a trip, corporate credit cards and per diem allowances are out of scope for now.
The connection to the accounting system is by CSV file only; no direct link is built in this project.
