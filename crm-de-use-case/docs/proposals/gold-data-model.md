# Gold data model (Salesforce contract)

The target model Salesforce expects, for the first use case. Source: a screenshot shared by the user on 2026-11-26 (title "ZGP – Business Partner"). **Types, nullability and exact field names are not confirmed**; they are transcribed from the image. Scope: business partners that are natural persons only ("currently only natural persons"). Organizations and groups are out of scope for this use case.

The diagram implies a current-state model: one row per entity key, not a history of messages. Silver is undecided and deliberately not mapped here.

## Relationships

- BusinessPartner <-> PartnerRelation: N:M (a relation links two business partners).
- BusinessPartner -> Address, ExternalIdentifier, BankingAccount, CommunicationChannel: each 1:N.

## Entities

Fields in **bold** are the identifiers shown in bold in the image.

### BusinessPartner

| Field | Note |
|---|---|
| **BusinessPartnerId** | |
| Partner.Type | = Person |
| Partner.Kind | |
| Name | First name, last name |
| DateOfBirth | |
| Language | |
| IsNaturalPerson | |
| Status | Active/Inactive |
| CreatedDate | |
| LastModifiedDate | |

### PartnerRelation

| Field | Note |
|---|---|
| **Partner1** | BusinessPartnerId |
| **Partner2** | BusinessPartnerId |
| Type | e.g. IsMarriedTo, HasChild, IsGuardian |
| ValidFrom | |
| ValidTo | |
| Status | Active/Inactive |
| CreatedDate | |
| LastModifiedDate | |

### Address

| Field | Note |
|---|---|
| **AddressId** | |
| **BusinessPartnerId** | |
| AddressUsage | e.g. Primary, Correspondence, Billing |
| Street | |
| HouseNumber | |
| PostalCode | |
| City | |
| Country | |
| ValidFrom | |
| ValidTo | |
| IsPrimary | Yes/No |

### ExternalIdentifier

| Field | Note |
|---|---|
| **BusinessPartnerId** | |
| Id | |
| Application | e.g. BCA, Leasis, Kredis |
| Role | e.g. Customer, ContractPartner |
| IsInactive | Yes/No |
| ValidFrom | |
| ValidTo | |
| CreatedDate | |
| LastModifiedDate | |

### BankingAccount (ZGP)

| Field | Note |
|---|---|
| **BusinessPartnerId** | |
| BankingAccountId | |
| IBAN | |
| SWIFTCode | BIC |
| AccountHolder | |
| AccountName | |
| BankName | |
| BankAccountNumber | |
| AccountUsage | e.g. Payment, Refund |
| IsPrimary | Yes/No |
| ValidFrom | |
| ValidTo | |

### CommunicationChannel

| Field | Note |
|---|---|
| **CommunicationId** | |
| **BusinessPartnerId** | |
| Type | e.g. Email, BusinessEmail, Phone, Mobile, Fax |
| Value | |
| IsPrimary | Yes/No |
| IsVerified | Yes/No |
| ValidFrom | |
| ValidTo | |
| CreatedDate | |
| LastModifiedDate | |

## Observations

- Keys are only partly explicit in the image: ExternalIdentifier and BankingAccount show `BusinessPartnerId` in bold with `Id` / `BankingAccountId` below it, so their row keys are unconfirmed. PartnerRelation has no relation id, only Partner1 + Partner2 (+ Type, ValidFrom would likely be needed for uniqueness).
- Not every entity has Created/LastModifiedDate (Address and BankingAccount do not).
