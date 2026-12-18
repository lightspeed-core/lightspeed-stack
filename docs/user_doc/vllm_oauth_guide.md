# vLLM OAuth2 Guide

This guide covers OAuth2 client-credentials support for the vLLM inference
provider: when to use it, how to configure it, how Lightspeed Core Stack
fetches and refreshes tokens, and what happens when the token endpoint
fails.

---

- [Introduction](#introduction)
- [Configuration](#configuration)
- [oauth field reference](#oauth-field-reference)
- [Per-identity-provider settings](#per-identity-provider-settings)
- [Token lifecycle](#token-lifecycle)
- [Failure behavior](#failure-behavior)
- [TLS and proxy](#tls-and-proxy)
- [Security notes](#security-notes)
- [Using OAuth2 with OGX](#using-oauth2-with-ogx)
- [Known gaps](#known-gaps)
- [Troubleshooting](#troubleshooting)

---

# Introduction

Set an `oauth` block on a `vllm` inference provider when the vLLM endpoint
sits behind an OAuth2 gateway or identity provider that issues short-lived
access tokens with the client-credentials grant. Lightspeed Core Stack
fetches a token, sends it as the `Authorization: Bearer` header on every
vLLM request, and refreshes it before it expires. No pod restart is needed
when tokens expire.

OAuth2 works only on LCORE's own vLLM provider. The OGX request path does
not use it. See [Using OAuth2 with OGX](#using-oauth2-with-ogx).

# Configuration

Add an `oauth` block under the provider's `config`:

```yaml
inference:
  providers:
    - type: vllm
      id: vllm
      config:
        base_url: https://vllm.example.com/v1
        oauth:
          token_url: https://idp.example.com/token
          client_id: ${env.OAUTH_CLIENT_ID}
          client_secret: ${env.OAUTH_CLIENT_SECRET}
```

Notes:

- `oauth` and `api_key` cannot both be set. Configuration loading fails
  when both are present.
- `base_url` can also come from the `VLLM_BASE_URL` environment variable
  when the config field is unset. When neither is set, LCORE fails to
  start.
- `${env.*}` references inside the `oauth` block resolve at configuration
  load time. Kubernetes Secrets injected as environment variables work
  with no extra setup. A new `client_id` or `client_secret` takes effect
  after a restart.

# oauth field reference

| Field | Required | Description |
|-------|----------|-------------|
| `token_url` | Yes | OAuth2 token endpoint that issues access tokens. Must not contain a username or password, or secrets in the query string. |
| `client_id` | Yes | OAuth2 client ID used to authenticate at the token endpoint. |
| `client_secret` | Yes | OAuth2 client secret used to authenticate at the token endpoint. |
| `scope` | No | Space-separated permissions to request. Sent only when set. |
| `audience` | No | Sent as the `audience` parameter only when set. Auth0 requires it for client credentials. |
| `resource` | No | Sent as the RFC 8707 `resource` parameter only when set. Used by Microsoft Entra ID v1 and ADFS. |
| `grant_type` | No (default `client_credentials`) | OAuth2 grant type. Only `client_credentials` is supported. |
| `client_auth_method` | No (default `post_body`) | `post_body` sends the credentials in the form body (client_secret_post). `basic_auth` sends them as an HTTP Basic header (client_secret_basic). |

Unknown keys inside `oauth` are rejected at configuration load time.

For `basic_auth`, LCORE form-encodes `client_id` and `client_secret`
before the Base64 encoding, per RFC 6749 §2.3.1. If `basic_auth` fails
with credentials that contain special characters, use `post_body` when
the identity provider supports it.

# Per-identity-provider settings

The table lists the fields each provider usually needs. Only the `oauth`
block is shown; the rest of the entry stays as in
[Configuration](#configuration).

| Identity provider | Fields to set |
|-------------------|---------------|
| Keycloak / Red Hat build of Keycloak | Defaults work. Add `scope` when the client is restricted to specific scopes. |
| Okta | `scope` with the custom scopes the client may use. |
| Auth0 | `audience`. Client credentials fail without it. |
| Microsoft Entra ID v2 | `scope: api://<API application client ID>/.default`. The client ID belongs to the API application that protects vLLM, not to the calling client. |
| Microsoft Entra ID v1 / ADFS | `resource`, for example the vLLM API URL or an application ID GUID. |
| Apigee | `client_auth_method: basic_auth` is common. Apigee returns `expires_in` as a string, which LCORE accepts. |
| AWS Cognito | `scope` with resource-server scopes. |

Examples for the common cases:

Keycloak:

```yaml
oauth:
  token_url: https://keycloak.example.com/realms/lightspeed/protocol/openid-connect/token
  client_id: ${env.OAUTH_CLIENT_ID}
  client_secret: ${env.OAUTH_CLIENT_SECRET}
```

Auth0:

```yaml
oauth:
  token_url: https://tenant.us.auth0.com/oauth/token
  client_id: ${env.OAUTH_CLIENT_ID}
  client_secret: ${env.OAUTH_CLIENT_SECRET}
  audience: https://vllm.example.com
```

Microsoft Entra ID v2:

```yaml
oauth:
  token_url: https://login.microsoftonline.com/<tenant-id>/oauth2/v2.0/token
  client_id: ${env.OAUTH_CLIENT_ID}
  client_secret: ${env.OAUTH_CLIENT_SECRET}
  # The client ID of the API application that protects vLLM, not of this
  # calling client:
  scope: api://<api-application-client-id>/.default
```

Microsoft Entra ID v1:

```yaml
oauth:
  token_url: https://login.microsoftonline.com/<tenant-id>/oauth2/token
  client_id: ${env.OAUTH_CLIENT_ID}
  client_secret: ${env.OAUTH_CLIENT_SECRET}
  resource: https://vllm.example.com
```

Apigee:

```yaml
oauth:
  token_url: https://apigee.example.com/oauth/token
  client_id: ${env.OAUTH_CLIENT_ID}
  client_secret: ${env.OAUTH_CLIENT_SECRET}
  client_auth_method: basic_auth
```

# Token lifecycle

LCORE fetches a token lazily, on the first outbound vLLM request:

- With model discovery enabled (the default), the first fetch happens
  during model discovery at startup.
- With `skip_model_discovery: true`, the first fetch happens on the first
  inference request.

When the token endpoint returns `expires_in`, LCORE refreshes the token on
the first request after 75 percent of the lifetime has elapsed, or 60
seconds before expiry, whichever comes first. The refresh never happens
before half the lifetime has elapsed.

`expires_in` may be an integer or a numeric string. When it is missing or
invalid, LCORE disables proactive refresh, and a 401 from vLLM is then the
only refresh trigger. An invalid value also logs a warning.

A 401 from vLLM triggers one refresh and one retry with the new token.
The request fails after a second 401.

Concurrent requests share one token fetch: a request that needs a token
waits for a fetch already in progress and reuses the result. While the
cached token is still valid, requests don't wait for a refresh in
progress; they use the cached token. The token request timeout is 10
seconds per phase (connect, read, write, pool), so a request can wait
longer than 10 seconds in total.

# Failure behavior

| Scenario | Behavior |
|----------|----------|
| Token endpoint fails at startup, discovery enabled | LCORE fails to start. |
| Token endpoint fails, `skip_model_discovery: true` | LCORE starts. The first inference request fails. The next request tries again. |
| Refresh fails while the cached token is still valid | LCORE logs a warning and uses the cached token. The next request tries to refresh again. |
| Refresh fails after the token expired | The request fails and LCORE returns a 503. |
| Token endpoint hangs | Only the request doing the refresh waits for the token request, up to the timeout for each phase. Other requests keep using the cached token while it is valid. After the token expires, requests wait for the token request and fail if it fails. |
| vLLM returns 401 with a valid-looking token | One forced refresh and one retry. |
| Gateway recovers | The next request's refresh succeeds. No restart needed. |

To start LCORE without the identity provider reachable, set
`skip_model_discovery: true` and list the models under `allowed_models`:

```yaml
inference:
  providers:
    - type: vllm
      id: vllm
      skip_model_discovery: true
      allowed_models: [my-model]
      config:
        base_url: https://vllm.example.com/v1
        oauth:
          token_url: https://idp.example.com/token
          client_id: ${env.OAUTH_CLIENT_ID}
          client_secret: ${env.OAUTH_CLIENT_SECRET}
```

# TLS and proxy

The vLLM client and the token client both use the standard environment
variables:

- `SSL_CERT_FILE` and `SSL_CERT_DIR` point at a private CA bundle or
  directory. When neither is set, the system trust store is used: the
  system OpenSSL store on Linux, the OS trust store on macOS and Windows.
- `HTTP_PROXY`, `HTTPS_PROXY`, and `NO_PROXY` route requests through a
  proxy.

Both clients share the same environment:

- When `token_url` and `base_url` use different certificate authorities,
  put both in one combined CA bundle in `SSL_CERT_FILE`.
- When only one of them should go through the proxy, set the proxy
  variables and list the host that connects directly in `NO_PROXY`.

# Security notes

- Use `https://` for both `token_url` and `base_url`. Over plain `http://`
  the client secret and the bearer token travel unencrypted. Use plain
  HTTP only for local testing.
- Logs never contain tokens, client credentials, or token endpoint
  response bodies. Only the OAuth2 auth layer's own log lines omit the
  token URL's query string. LCORE prints the loaded configuration,
  including the full `token_url`, in the startup log and returns it from
  `/config`, so `token_url` must not contain secrets such as an API
  gateway key in the query string.
- The provider `config` block, including `oauth`, is masked in telemetry
  snapshots.

# Using OAuth2 with OGX

> [!IMPORTANT]
> Do not set `config.oauth` on a vLLM provider while OGX is in use.
> OAuth2 works only on LCORE's own vLLM provider. LCORE copies the
> `oauth` block into the generated OGX config, OGX ignores it, and OGX
> fails to start when the block's `${env.*}` variables are not set where
> OGX runs.

# Known gaps

- Client authentication without a shared secret
  (`private_key_jwt`, `client_secret_jwt`, mTLS) is not supported.
- The token is sent only as `Authorization: Bearer`. Other token types
  such as DPoP are not supported.
- Token request parameters beyond `scope`, `audience`, and `resource` are
  not supported, and extra headers on the token request cannot be
  configured.
- `resource` accepts one value.
- Workload identity (IRSA, EKS Pod Identity, Azure Workload Identity,
  GCP Workload Identity Federation) and per-user token forwarding are not
  supported.
- Static extra headers on vLLM requests, such as a gateway API key, are a
  separate feature that is not available yet.

# Troubleshooting

| Log message | Meaning |
|-------------|---------|
| `OAuth2 token fetch for provider 'vllm' from 'https://idp.example.com/token' failed (RequestError: HTTP 401).` | The token endpoint rejected the request. Check `client_id`, `client_secret`, and `client_auth_method`. |
| `OAuth2 token refresh for provider 'vllm' from '...' failed (...). Using the cached token.` | The refresh failed while the cached token was still valid. The next request tries again. |
| `Token endpoint '...' for provider 'vllm' returned an invalid expires_in value.` | The response had an `expires_in` that is not a positive integer or numeric string. Refresh happens only after a 401. |

A 503 on an inference request with a token failure in the logs usually
means the token endpoint is down and the cached token expired.
