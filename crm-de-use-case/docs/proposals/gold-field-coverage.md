# Gold field coverage against the current samples

Which fields of the Gold model ([gold-data-model.md](gold-data-model.md)) can be found in the samples we have, and which cannot. Date: 2026-11-26.

**Basis and limits.** Only the two synthetic JSON samples in `samples/json/` were used (converted from the POC XML; see open question 7 in [architecture.md](../architecture.md)). They are:

- `0183464270_Organization_BupaModify.json`: one **Organization** partner message (`BusinessPartnerMessage`). Gold is natural persons only, so person-specific fields cannot appear in it. "Not in sample" for those fields means *not verifiable*, not *SAP does not send it*.
- `BuPaRelations.json`: one relations message (`BuPaRelationsMessage`) with relations and external identifiers.

Real SAP payloads may differ. Paths are relative to the message root. Mappings marked "likely" or "unclear" are my reading of the field names, not confirmed.

## Summary

| Gold entity | Fields | Found | Likely / unclear | Not in sample |
|---|---:|---:|---:|---:|
| BusinessPartner | 10 | 3 | 3 | 4 |
| PartnerRelation | 8 | 5 | 1 | 2 |
| Address | 11 | 9 | 2 | 0 |
| ExternalIdentifier | 9 | 5 | 1 | 3 |
| BankingAccount | 12 | 0 | 0 | 12 |
| CommunicationChannel | 10 | 0 | 0 | 10 |

(`BusinessPartnerId` on child entities counts as found where the entity has data in the samples, since it is the message root id. For BankingAccount and CommunicationChannel there is no data at all, so all fields count as not in sample. "Likely / unclear" includes fields only derivable from message-level metadata.)

Headline: **BankingAccount and CommunicationChannel are completely absent** (nothing resembling IBAN, bank, email, phone or fax anywhere in the samples; the `Email`/`Phone` entries under `MarketingBlockade` are marketing-consent flags, not contact data). No sample has `CreatedDate`. Person attributes cannot be checked because no Person sample exists.

## BusinessPartner

| Gold field | Status | Where in the sample / comment |
|---|---|---|
| BusinessPartnerId | Found | `BusinessPartnerId` (message root) |
| Partner.Type | Found | `Partner.Type` (here `Organization`; Gold expects `Person`) |
| Partner.Kind | Found | `Partner.Kind` (here `OrganizationCommon`; person values unknown) |
| Name (first, last) | Not in sample | Only `Partner.Organization.Name.Name`. No Person node in any sample. |
| DateOfBirth | Not in sample | Needs a Person sample |
| Language | Unclear | No partner-level language. `Language` only appears in `PreprocessedLetterParts` (`DE`). May be a different concept (letter language). |
| IsNaturalPerson | Not in sample | Not a field; derivable from `Partner.Type = Person` |
| Status (Active/Inactive) | Likely | `Partner.InactiveStatus.InactiveFlag` ("false"). Also `ArchivingFlag`. Semantics to confirm. |
| CreatedDate | Not in sample | Nothing. `Partner.Method = Create` is a message action, not a date. |
| LastModifiedDate | Likely | `LastChangedDate` + `LastChangedTime` (`LastChangedBy` also present). Date and time are separate fields, time has no timezone. |

## PartnerRelation (from `BuPaRelations.json`)

| Gold field | Status | Where in the sample / comment |
|---|---|---|
| Partner1 | Found | `Relations.Relation[].Partner1` (equals the message `BusinessPartnerId` in the sample) |
| Partner2 | Found | `Relations.Relation[].Partner2` |
| Type | Found | `Relations.Relation[].Type` (sample: `LegalRepresentative`; Gold examples such as `IsMarriedTo` / `HasChild` are not seen, so the value vocabulary is unverified) |
| ValidFrom | Found | `ValidDateFrom` |
| ValidTo | Found | `ValidDateTo` |
| Status (Active/Inactive) | Not in sample | Only `Method` (`Create`). Could be derived from `ValidDateTo` or a delete `Method`; unknown. |
| CreatedDate | Not in sample | |
| LastModifiedDate | Likely | Message-level `LastChangedDate` + `LastChangedTime`; applies to the whole message, not per relation |

Observation: both relations in the sample have the **same `RelationId`** (`000002219835`) with different `Partner2`, so `RelationId` is not unique per relation, and Gold has no relation id anyway. Row identity in Gold needs defining (Partner1 + Partner2 + Type + ValidFrom is a candidate).

## Address (from `Addresses.Address[]` in the organization sample)

| Gold field | Status | Where in the sample / comment |
|---|---|---|
| AddressId | Found | `AddressId` |
| BusinessPartnerId | Found | Message root `BusinessPartnerId` |
| AddressUsage | Likely | `Usages.Usage[].Type` (sample: `Default`). Gold examples are Primary / Correspondence / Billing; the value mapping is unknown. Usage is a list, so one address can have several usages. |
| Street | Found | `Street` |
| HouseNumber | Found | `HouseNumber` |
| PostalCode | Found | `PostalCode` |
| City | Found | `City` |
| Country | Found | `Country` (also `CountrySymbol`) |
| ValidFrom | Found | `ValidityPeriod.FromDate` (usages have their own `ValidityPeriod`) |
| ValidTo | Found | `ValidityPeriod.ToDate` (`9999-12-31` means open ended) |
| IsPrimary | Unclear | Candidate `IsStandard` ("true") at address level; each usage also has its own `IsStandard` ("false"). Which one means primary needs confirming. |

## ExternalIdentifier (from `ExternalIdentifiers.ExternalIdentifier[]`, both samples)

| Gold field | Status | Where in the sample / comment |
|---|---|---|
| BusinessPartnerId | Found | Message root `BusinessPartnerId` |
| Id | Found | `Id` |
| Application | Found | `Application`. Values seen: `ACCIPIENS`, `KREDIS`, `LEASIS`, `BCA`, `IBA`. Gold lists BCA, Leasis, Kredis only; case differs and others exist. |
| Role | Found | `Role` (`Customer`, `PrivateCarLessee`, `BusinessPartnerAccipiens`) |
| IsInactive | Found | `IsInactive` |
| ValidFrom | Not in sample | |
| ValidTo | Not in sample | |
| CreatedDate | Not in sample | |
| LastModifiedDate | Likely | Message-level `LastChangedDate` + `LastChangedTime` only |

Observations: the same `Id` (`1026350`) appears under two applications (`KREDIS`, `BCA`) and two `LEASIS` ids share the same role, so the row key must include Application (and probably Role + Id). Addresses also carry a nested `ExternalIdentifiers.Identifier.Value`, which is a different thing and not part of this Gold entity.

## BankingAccount

All 12 fields are **not in any sample**: BankingAccountId, IBAN, SWIFTCode, AccountHolder, AccountName, BankName, BankAccountNumber, AccountUsage, IsPrimary, ValidFrom, ValidTo (and the BusinessPartnerId link). No bank-related tag exists in the samples.

## CommunicationChannel

All 10 fields are **not in any sample**: CommunicationId, Type, Value, IsPrimary, IsVerified, ValidFrom, ValidTo, CreatedDate, LastModifiedDate (and the BusinessPartnerId link). The only Email/Phone strings are `MarketingBlockade.BlockType` consent flags.

## Present in the samples but not in Gold

Not mapped to any Gold field (not necessarily needed, listed for awareness): `InOrderControl` (queue id, counter, exception mode), `LegacyLandscapeContext`, `TestMode`, `Partner.Roles`, `Partner.Organization.*` (organization attributes; out of scope for natural persons), `DataProtection` / `MarketingData` consent and blockade structures, `Partner.RiskWeighting`, `Caution`, `RegistrationData`, `DrivingLicence`, `BusinessObjects.DistributionList`, `LegacyInformations`, `FrenchData`, `PreprocessedLetterParts`. `InOrderControl.Counter` is a likely candidate for ordering messages per business partner (see open question 5), unconfirmed.

## What would close the gaps

1. A **Person** `BupaModify` message (name, birth date, language, status).
2. Messages that carry **bank accounts** and **communication data**, or confirmation of which SAP message types deliver them (they may come from a different message type or system).
3. Confirmation of the mappings marked likely/unclear (Status, IsPrimary, AddressUsage values, LastModifiedDate composition) and of how `CreatedDate` is obtained.
