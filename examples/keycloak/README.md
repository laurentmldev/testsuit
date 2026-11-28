# A Keycloak realm for testsuit's login

`testsuit-realm.json` is a realm to import (`kc.sh import --file testsuit-realm.json`, or *Create realm* → *Browse*
in the admin console) to try testsuit's optional login ([README, Login and app roles](../../README.md#login-and-app-roles)),
or to start a lab's realm from:

- the client `testsuit`: confidential, standard flow only (no implicit flow, no direct access grants), PKCE `S256`,
  exact redirect URIs (`<public_url>/app/auth/callback`), an audience mapper putting `testsuit` in the access
  tokens' `aud` (tsqd checks it);
- its client roles: the app roles `lab-viewer`, `lab-editor`, `lab-admin`, and the data role `zoneL-data` (for the
  `roles` of a data source), given through groups (`testsuit-guests`, `testsuit-editors`, `testsuit-admins`, `zoneL`);
- the client `testsuit-ci`: a service account only (client credentials grant), with `lab-editor`, for `tsq` and CI
  (`TSQ_TOKEN=$(curl -s -d grant_type=client_credentials -u testsuit-ci:<secret> <issuer>/protocol/openid-connect/token | jq -r .access_token)`);
- test users `gina`, `eddy` and `ada` (password `change-me`, to change at the first login);
- brute force protection on.

Before any real use: change both client secrets (*Clients* → *Credentials*), the redirect URIs and the post-logout
redirect URIs to your `public_url`, set `sslRequired` to `all`, and remove the test users.

The matching `testsuit.toml`:

```toml
[ui]
public_url = "http://127.0.0.1:8650"

[auth]
issuer = "http://keycloak.example.org:8080/realms/testsuit-lab"
client_id = "testsuit"
client_secret_file = "secrets/testsuit-oidc"     # holds change-me-testsuit-secret, until changed

[auth.roles]
guest = ["lab-viewer"]
editor = ["lab-editor"]
admin = ["lab-admin"]
```
