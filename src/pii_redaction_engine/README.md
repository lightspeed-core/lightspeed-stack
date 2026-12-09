# PII Redaction Engine

PII and sensitive-data redaction for Lightspeed Core, built on
[Microsoft Presidio](https://github.com/data-privacy-stack/presidio). It detects
and replaces sensitive values in text with typed markers (`<PERSON>`,
`<EMAIL_ADDRESS>`, …), using regex recognizers for structured data and a spaCy
NLP model for free-text entities.

```python
from pii_redaction_engine.anonymizer import PIIAnonymizer

anonymizer = PIIAnonymizer()
anonymizer.anonymize_text("sam@redhat.com from Red Hat asks about OpenShift")
# -> "<EMAIL_ADDRESS> from Red Hat asks about OpenShift"
```

Which entities, allow/deny lists, and options apply are configured with
`RedactionConfig`:

```python
from pii_redaction_engine.anonymizer import (
    DEFAULT_ENTITIES,
    PIIAnonymizer,
    RedactionConfig,
)

anonymizer = PIIAnonymizer(
    RedactionConfig(
        entities=DEFAULT_ENTITIES | {"ORGANIZATION"},  # also redact organizations
        allow_list=["OpenShift", "RHEL"],              # ...but keep these
        deny_list={"ORGANIZATION": ["Red Hat"]},       # always redact these
    ),
)
```

PII redaction uses Explosion's `en_core_web_lg`, spaCy's large English pipeline,
for named entity recognition.
[GitHub release repository](https://github.com/explosion/spacy-models) ·
[Hugging Face model card](https://huggingface.co/spacy/en_core_web_lg)

For a local installation, use spaCy's downloader to install the model from
the GitHub release repository.

```
python -m spacy download en_core_web_lg
```

The container image does not run that downloader. Konflux builds are hermetic,
so `deploy/lightspeed-stack/Containerfile` installs the pinned `en_core_web_lg`
3.8.0 wheel prefetched from `.konflux/artifacts.lock.yaml`. Image builds with
network access download that same wheel with `curl` and check it against
`.konflux/pii-redaction-model/checksums.txt`.

`en_core_web_lg` ships without a torch dependency, which keeps the install
lightweight. The trade-off is weaker person/location recall: it mislabels many
non-English place names and surnames as organizations, which are exempt from
redaction by default.

## What gets redacted 

The entity types in the two tables here are the *complete* detectable set. 
Each detected value is replaced with a typed `<ENTITY_TYPE>` marker (Presidio's
default `replace` operator), e.g. `<EMAIL_ADDRESS>`, `<PERSON>`.

Redacted by default (`DEFAULT_ENTITIES`):

| Entity | Marker | Detected by | Notes |
|---|---|---|---|
| `EMAIL_ADDRESS` | `<EMAIL_ADDRESS>` | custom `EmailRecognizer` (regex/structural) | Also handles emails split by special characters. |
| `HOSTNAME` | `<HOSTNAME>` | custom `HostnameRecognizer` (structural) | ccTLD / internal-TLD aware; disambiguates domains from file extensions in support text. |
| `IP_ADDRESS` | `<IP_ADDRESS>` | `IpRecognizer` (structural) | IPv4/IPv6. |
| `PHONE_NUMBER` | `<PHONE_NUMBER>` | `PhoneRecognizer` | ~60 curated regions; CZ/VN deliberately excluded (their formats collide with CVE/Bugzilla IDs). |
| `CREDIT_CARD` | `<CREDIT_CARD>` | `CreditCardRecognizer` (Luhn checksum) | Major card formats; checksum keeps false positives low. |
| `US_SSN` | `<US_SSN>` | `UsSsnRecognizer` | `ddd-dd-dddd` with context; Presidio rejects obviously-fake/sequential values. |
| `US_ITIN` | `<US_ITIN>` | `UsItinRecognizer` | Individual taxpayer id; SSN-like strict format. |
| `IBAN_CODE` | `<IBAN_CODE>` | `IbanRecognizer` (checksum) | International bank account numbers. |
| `CRYPTO` | `<CRYPTO>` | `CryptoRecognizer` (checksum) | Bitcoin-style wallet addresses. |
| `ABA_ROUTING_NUMBER` | `<ABA_ROUTING_NUMBER>` | `AbaRoutingRecognizer` (checksum) | US bank routing numbers. |
| `PERSON` | `<PERSON>` | spaCy NER | Case-sensitive; recall limited for non-English names (see trade-off above). |
| `LOCATION` | `<LOCATION>` | spaCy NER + case-normalized pass | A second pass over a title-cased copy recovers ALL-CAPS place names (e.g. address blocks). |

The financial/government-id types above are all backed by a checksum or a strict
format, so they stay reliable under the no-threshold `analyze()` this engine uses.
Presidio's looser predefined recognizers that match bare digit runs
(`US_BANK_NUMBER`, `US_PASSPORT`, `US_DRIVER_LICENSE`, `MEDICAL_LICENSE`) are
intentionally **not** registered: they flag ordinary support-text identifiers
(CVE, Bugzilla, build and case numbers) and `MEDICAL_LICENSE` even checksum-matches
substrings inside IBANs.

Detectable but off by default — opt in via `RedactionConfig.entities` (their
recognizers are already registered):

| Entity | Marker | Why it is off |
|---|---|---|
| `ORGANIZATION` | `<ORGANIZATION>` | Over-flags product/tech names (`OpenShift`, `RHEL`, `Sosreport`); usually paired with an `allow_list` when enabled. |
| `URL` | `<URL>` | URLs are usually wanted in telemetry. |

### LCORE-specific tuning

Domain tuning beyond the entity selection above:

- **Structural matches outrank NER guesses** — an IP/hostname/email/URL matched by
  regex is not re-labelled as a person/location by the model.
- **Custom recognizers** — `EmailRecognizer` and `HostnameRecognizer` (see table),
  tuned for Red Hat support text.
- **Case-normalization pass** — recovers ALL-CAPS locations spaCy's case-sensitive
  NER misses.
- **allow_list / deny_list** — keep specific terms even if detected, or always
  redact given terms regardless of what the model detects.

## Provenance and attribution

This code is **vendored** from Red Hat's internal `data-anonymizer` library
(`gitlab.cee.redhat.com/uxe-data-ai-solutions/data-anonymizer`), developed by the
UXE Data & AI Solutions team for the Ask Red Hat agent. It was vendored rather than 
consumed as an external dependency to keep it maintainable within Lightspeed Core 
without a cross-repo release and support burden.

Original authors / contributors to `data-anonymizer`:
- Ryan Mullett (rdmullett)
- Vamsi Mathala (vamsi-01)
- Michael Hoang (mike-hoang)

The Lightspeed Core team maintains this copy and owns its tuning, testing,
accuracy bar, and support for Lightspeed workloads. Redaction is not guaranteed 100% 
correct for every PII variation; validation for Lightspeed is owned in this repository.

Licensed under Apache-2.0 (the Lightspeed Core license). Presidio and the spaCy
models are used under their respective open-source licenses.
