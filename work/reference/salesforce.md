Read this before the first `sf` call, or before writing a recon brief that will make one.

Query Salesforce yourself rather than asking a person. The CLI is signed in to production as org `scprod`, which is not the default target, so every call names it:

```
sf data query -q "SELECT COUNT() FROM Eligibility__c WHERE CreatedDate = LAST_N_DAYS:30" -o scprod --json
sf sobject describe -s Eligibility__c -o scprod --json
```

Reads are ungated. Writes are refused by the gate with no word, and that refusal is the whole guarantee, whatever the profile grants. Measured 2026-11-06 the login is the `BI Query User` profile with the `BI_Data_Query` permission set, `PermissionsViewAllData` true and `PermissionsModifyAllData` false, and field-level security hides some fields that exist and that Apex reads (`AccountContactRelation.Roles` and `IsActive`, `BOP_Complex__c.Complex_Code__c` and `Last_Report_Sent__c` among them). A describe or an `INVALID_FIELD` on a field the Apex names means the login cannot see it, not that it is absent; `FieldDefinition` and the tooling API's `CustomField` show what really exists. Never work around a Salesforce denial or ask to relax it; a needed write is Jon's, and it stops the run.

Query shape, every call and every brief that makes one: one statement beginning `SELECT`, nothing chained or after a semicolon; SOQL only, never Apex or anonymous Apex, since SOQL cannot mutate; a `LIMIT` except on an aggregate such as `COUNT()`; `COUNT()`, `GROUP BY` and aggregates over row dumps; no personal field (name, email address, phone number, date of birth, postal address) unless the agreed scope names it; and an empty result says whether the thing does not exist or the identity cannot see it.

Salesforce has no capture, so the first agent needing an object describes it once into `recon-facts.md` in the run's scratchpad, and every later brief says to read that file first.

Hand Jon a query only when no CLI reaches the answer, saying why: all in one message, one fenced block each, the question above and the meaning of each result below.

README "Salesforce access" has the org details and the reasons.
