# Financial Instrument and Market Listing Model

## Status and scope

This document describes the target data model for representing equities, foreign-exchange pairs, and spot-crypto pairs consistently. It is an architecture proposal; the tables and relationships below are not yet implemented in the Django application.

The model separates three concepts that are often conflated:

1. **Instrument identity**: what financial product or pair is being traded.
2. **Market listing**: where and in which currency that instrument is quoted or traded.
3. **Broker identifier**: the connector-specific identifier used by a particular trading account.

A broker or connector is not itself a marketplace. For example, DEGIRO is the access channel for an account, while Euronext Paris is a market on which a security may be listed.

## Entity relationship diagram

```mermaid
erDiagram
    ASSET {
        bigint id PK
        string asset_type
        string identifier_scheme
        string code
        string network
        string contract_address
        string name
    }

    INSTRUMENT {
        bigint id PK
        string kind
        string name
        boolean is_active
        datetime created_at
    }

    INSTRUMENT_IDENTIFIER {
        bigint id PK
        bigint instrument_id FK
        string scheme
        string namespace
        string value
    }

    INSTRUMENT_PAIR {
        bigint instrument_id PK, FK
        string pair_kind
        bigint base_asset_id FK
        bigint quote_asset_id FK
    }

    MARKETPLACE {
        bigint id PK
        string identifier_scheme
        string code
        string name
        string market_type
    }

    INSTRUMENT_LISTING {
        bigint id PK
        bigint instrument_id FK
        bigint marketplace_id FK
        bigint listing_currency_id FK
        string symbol
        string market_code
        boolean is_active
    }

    BROKER_INSTRUMENT_MAPPING {
        bigint id PK
        bigint trading_account_id FK
        string broker_instrument_id
        bigint listing_id FK
    }

    POSITION {
        bigint id PK
        bigint trading_account_id FK
        bigint listing_id FK
        string broker_instrument_id
        decimal quantity
        decimal current_price
        string price_currency
    }

    TRADING_TRANSACTION {
        bigint id PK
        bigint trading_account_id FK
        bigint listing_id FK
        string broker_instrument_id
        datetime timestamp
        string side
        decimal quantity
        decimal price
        string currency
    }

    MARKET_QUOTE {
        bigint id PK
        bigint listing_id FK
        datetime observed_at
        decimal price
        decimal bid
        decimal ask
        bigint price_currency_id FK
    }

    ASSET ||--o{ INSTRUMENT_PAIR : "base asset"
    ASSET ||--o{ INSTRUMENT_PAIR : "quote asset"
    INSTRUMENT ||--o{ INSTRUMENT_IDENTIFIER : "has identifiers"
    INSTRUMENT ||--o| INSTRUMENT_PAIR : "may be a pair"
    INSTRUMENT ||--o{ INSTRUMENT_LISTING : "has listings"
    MARKETPLACE ||--o{ INSTRUMENT_LISTING : "hosts"
    ASSET ||--o{ INSTRUMENT_LISTING : "listing currency"
    TRADING_ACCOUNT ||--o{ BROKER_INSTRUMENT_MAPPING : "uses broker identifiers"
    INSTRUMENT_LISTING ||--o{ BROKER_INSTRUMENT_MAPPING : "resolves to"
    TRADING_ACCOUNT ||--o{ POSITION : "owns"
    INSTRUMENT_LISTING o|--o{ POSITION : "identifies"
    TRADING_ACCOUNT ||--o{ TRADING_TRANSACTION : "executes"
    INSTRUMENT_LISTING o|--o{ TRADING_TRANSACTION : "concerns"
    INSTRUMENT_LISTING ||--o{ MARKET_QUOTE : "has quotes"
```

`MARKET_QUOTE` is optional if the application only needs to normalize broker positions and transactions. It is the natural extension if the application later stores market prices independently of broker-reported position snapshots.

## Tables

### `Asset`

Represents an elementary currency or cryptoasset used as a leg of a pair or as a listing currency.

| Column | Meaning |
| --- | --- |
| `id` | Internal primary key. |
| `asset_type` | `CURRENCY` or `CRYPTO`. |
| `identifier_scheme` | Identifier namespace, for example `ISO4217`, `CRYPTO_NATIVE`, or `CONTRACT`. |
| `code` | Canonical code such as `EUR`, `BTC`, or `USDT`. |
| `network` | Optional network for cryptoassets, such as `ethereum` or `bitcoin`. |
| `contract_address` | Optional token contract address. |
| `name` | Human-readable name. |

The logical identity is the asset type plus its identifier scheme and value. For contract-based tokens, network and contract address must be part of the identity; a ticker alone is not reliable enough to distinguish tokens.

### `Instrument`

Represents a canonical financial product independently of a marketplace.

| Column | Meaning |
| --- | --- |
| `id` | Internal primary key. |
| `kind` | `SECURITY`, `FX_PAIR`, or `CRYPTO_PAIR` for the initial scope. |
| `name` | Preferred display name. |
| `is_active` | Whether the instrument is available for normal use. |
| `created_at` | Creation timestamp. |

An instrument should be created once even if it is listed on several marketplaces.

### `InstrumentIdentifier`

Stores identifiers that refer to an `Instrument` without treating every identifier as a database key.

| Column | Meaning |
| --- | --- |
| `instrument_id` | Foreign key to `Instrument`. |
| `scheme` | Identifier standard, for example `ISIN` or `FIGI`. |
| `namespace` | Scope of the identifier, such as `GLOBAL`; use a provider or broker namespace for non-global identifiers. |
| `value` | Identifier value. |

Recommended uniqueness constraint: `(scheme, namespace, value)`. An ISIN is an instrument identifier; a ticker is normally a listing attribute because it can vary by marketplace.

### `InstrumentPair`

Stores the two ordered assets for FX and crypto-pair instruments.

| Column | Meaning |
| --- | --- |
| `instrument_id` | Primary key and foreign key to `Instrument`. |
| `pair_kind` | `FX` or `CRYPTO_SPOT`. |
| `base_asset_id` | Foreign key to the base asset. |
| `quote_asset_id` | Foreign key to the quote asset. |

Recommended constraints:

- Unique `(pair_kind, base_asset_id, quote_asset_id)`.
- `base_asset_id` and `quote_asset_id` must differ.
- The pair is directional: `EUR/USD` and `USD/EUR` are different instruments.

### `Marketplace`

Identifies a trading venue or a pricing venue/provider. The identifier must be namespaced because not all FX providers or crypto platforms use ISO MIC codes.

| Column | Meaning |
| --- | --- |
| `id` | Internal primary key. |
| `identifier_scheme` | For example `MIC`, `CRYPTO_EXCHANGE`, or `FX_PROVIDER`. |
| `code` | Code within that scheme, for example `XPAR` or `BINANCE`. |
| `name` | Human-readable name. |
| `market_type` | `EXCHANGE`, `CRYPTO_EXCHANGE`, `OTC_PROVIDER`, or another supported category. |

Recommended uniqueness constraint: `(identifier_scheme, code)`. Use ISO 10383 MIC codes when the venue has one; retain a suitable namespace for other marketplaces or providers.

### `InstrumentListing`

Represents one instrument as tradable or quoted on one marketplace.

| Column | Meaning |
| --- | --- |
| `id` | Internal primary key. |
| `instrument_id` | Foreign key to the canonical instrument. |
| `marketplace_id` | Foreign key to `Marketplace`. |
| `listing_currency_id` | Foreign key to the `Asset` used to quote prices. |
| `symbol` | Marketplace symbol, such as a ticker or pair symbol. |
| `market_code` | Optional raw market code received from a connector. |
| `is_active` | Whether this listing is active. |

Recommended natural uniqueness constraint: `(marketplace_id, instrument_id, listing_currency_id)`. This allows the same security to have distinct listings across venues or quote currencies. For pair instruments, the listing currency should match the pair's quote asset; validate this when creating or resolving a listing.

### `BrokerInstrumentMapping`

Maps a broker-specific product identifier to a normalized `InstrumentListing`.

| Column | Meaning |
| --- | --- |
| `id` | Internal primary key. |
| `trading_account_id` | Foreign key to the account in which the identifier was observed. |
| `broker_instrument_id` | Raw instrument/product identifier from the broker connector. |
| `listing_id` | Foreign key to the normalized listing. |

Recommended uniqueness constraint: `(trading_account_id, broker_instrument_id)`. Broker identifiers are source identifiers, not global instrument identifiers, and should not be used to merge products across brokers.

## Existing table integration

`Position` and `TradingTransaction` should gain a nullable `listing_id` foreign key. It is nullable so the application can retain broker data before an instrument has been resolved. Both tables should continue retaining the broker's raw instrument identifier for traceability and future remapping.

The current position fields such as `ticker`, `isin`, `market`, and `currency` can initially remain as broker-reported snapshots while existing rows are backfilled. Once normalized listing data is populated and verified, the application can decide which snapshot columns are still useful for historical audit purposes.

## Identity examples

### Equity

- Canonical instrument: security with ISIN `US0378331005`.
- Listing A: that instrument on `MIC:XNAS`, quoted in `USD`.
- Listing B: the same instrument on another marketplace, quoted in `EUR`.

The instrument is shared; the listings are separate. The ISIN identifies the security, while marketplace and listing currency distinguish the quote context.

### Foreign exchange

- Canonical instrument: `FX_PAIR(EUR, USD)`.
- Listing: the pair on a specific FX provider or venue.

The quote is expressed as units of USD per EUR. `FX_PAIR(USD, EUR)` is a separate instrument.

### Spot crypto

- Canonical instrument: `CRYPTO_PAIR(BTC, USDT)`.
- Listing A: the pair on Binance.
- Listing B: the pair on Kraken.

The same pair on two exchanges has one canonical pair identity and two marketplace listings. If token tickers are ambiguous, the `Asset` records must use network and contract identity rather than the ticker alone.

## Data ingestion and resolution

1. A broker connector returns a raw broker instrument ID and any available metadata: ISIN, ticker, market code, currency, and name.
2. The resolver first looks for an existing `BrokerInstrumentMapping` for the trading account and broker ID.
3. If there is no mapping, it attempts to resolve or create the canonical `Instrument` from its authoritative identifier or ordered pair.
4. It resolves the marketplace using its namespace and code, then creates or selects the corresponding `InstrumentListing`.
5. It stores the broker-to-listing mapping and attaches the listing to the position or transaction.
6. If resolution is ambiguous or incomplete, it leaves `listing_id` empty and preserves the raw broker data for later resolution.

Names and tickers are useful for display and matching candidates, but they must not be used alone as globally unique identities.

## References

- [ANNA: ISIN and other universal identifiers](https://anna-web.org/identifiers/)
- [ISO 10383: Market Identifier Codes](https://www.iso.org/standard/61067.html)
- [SIX: global financial data standards](https://www.six-group.com/en/products-services/financial-information/market-reference-data/data-standards.html)
- [OpenFIGI allocation rules](https://www.openfigi.com/about/allocation-rules)
