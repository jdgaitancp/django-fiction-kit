# Payloads and security

Jobs, queued mail and queued notifications need to cross a process boundary: from your web
process, through Redis or RabbitMQ, to a worker. Fiction Kit turns them into **signed JSON
payloads**. You won't usually call these modules directly, but they decide what you can
pass to a job, so it helps to know the rules.

## What can go in a payload

| Value | How it's stored |
|---|---|
| `None`, `bool`, `int`, finite `float`, `str` | As JSON |
| `list`, and `dict` with `str` keys | As JSON, recursively |
| `tuple`, `set`, `frozenset` | Tagged, and decoded with the same type |
| `datetime`, `date` | ISO 8601. Datetimes keep their UTC offset |
| `UUID`, `Decimal` | As strings. Decimals keep their exponent (`10.10` stays `10.10`) |
| `Enum` members | By class path and value, e.g. `myapp.enums:Status` |
| Saved model instances | As a reference only: `{"model": "app_label.model", "pk": ...}` |

Anything else raises `TypeError` when the payload is built, not later in the worker:

- Naive datetimes while `USE_TZ = True`. Use `django.utils.timezone.now()`.
- `NaN` and infinity, dicts with non-`str` keys, and `bytes`, `time` or `timedelta` values.
- Subclasses of containers, such as `OrderedDict`, `defaultdict` or named tuples. They would
  silently come back as their base type.
- Enums defined inside a function. They must be importable at module level.
- Unsaved model instances.
- A dict key named `__fiction__`, which is reserved for tagging.

## Models are re-fetched, not copied

As with Laravel's `SerializesModels`, only the model's label and primary key are stored. The
worker loads a fresh copy from the database, so:

- No field data, such as emails or addresses, is stored in the broker.
- The job sees the row as it is when it runs, not as it was when it was dispatched.
- The row is loaded through the model's `_base_manager`. A custom default manager that hides
  rows (for example "active only") won't make an existing row disappear.
- If the row was deleted in between, decoding raises `fiction_kit.serialization.ModelNotFound`.

## Signing

Every payload is signed before it leaves the process, and verified before anything in it is
decoded:

```python
from fiction_kit.signing import sign, unsign

token = sign({"invoice": invoice}, purpose="queue")
value = unsign(token, purpose="queue")  # {"invoice": <Invoice: ...>}
```

- **Readable tokens:** a token is `<json payload>:<signature>`. You can read the payload in
  your broker or the failed-jobs table, but you can't change it.
- **Algorithm:** HMAC-SHA256 through Django's `Signer`, keyed by `SECRET_KEY`.
- **Purpose-bound:** each purpose has its own salt. A payload signed for `"mail"` is rejected
  as a `"queue"` payload.
- **No expiry:** delayed jobs and `queue:retry` can run a payload days later. To limit how
  long a job may run, use the job's `retry_until`.
- **Verified first:** a tampered, truncated or forged token raises
  `fiction_kit.signing.InvalidSignature` before it is parsed. This matters because decoding
  an Enum imports its module, so unsigned data must never reach the decoder.

### Rotating `SECRET_KEY`

Jobs that are already queued were signed with the old key. To rotate without failing them,
use Django's `SECRET_KEY_FALLBACKS`:

```python
SECRET_KEY = "new-key"
SECRET_KEY_FALLBACKS = ["old-key"]  # keep until queued and failed jobs signed with it are gone
```

Remove the old key once nothing signed with it remains. After that, its payloads are
rejected.

## Errors

Every decoding error is a `fiction_kit.serialization.PayloadError`:

| Error | Meaning |
|---|---|
| `InvalidSignature` | The signature is missing or wrong, or was made for another purpose or key. |
| `InvalidPayload` | Malformed JSON, an unknown type tag, an enum that can't be loaded, or an unknown model. |
| `ModelNotFound` | A referenced row no longer exists. `model_label` and `pk` tell you which. |

Error messages and their tracebacks never include payload values, which may hold personal
data.
