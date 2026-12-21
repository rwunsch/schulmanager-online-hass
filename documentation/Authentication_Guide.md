# Authentication

How the integration logs in to Schulmanager Online. Implementation: `api.py` (requests) and `accounts.py` (several schools).

The older login with `/api/get-salt` and a salted hash no longer exists on the server (HTTP 404).

## Login

`POST https://login.schulmanager-online.de/api/login`

```json
{
  "emailOrUsername": "parent@example.com",
  "password": "...",
  "mobileApp": false,
  "institutionId": null
}
```

The answer contains a token (`jwt`) and the account (`user`). A wrong password gives HTTP 401.

## Several schools under one e-mail address

The server then answers without a token:

```json
{ "multipleAccounts": [ { "id": 111, "label": "School A" }, { "id": 222, "label": "School B" } ] }
```

These IDs are **user IDs**, one account per school. To choose a school, repeat the login with `"userId": 111` and `"institutionId": null`. Sending this ID as `institutionId` is rejected with HTTP 401.

Every school has its own token. Password and two-factor login are also set per school account.

## Two-factor login

If an account needs a code, the login answers HTTP 200 without a token, but with `requireTwoFactorEmailCode` or `requireTOTP`.

1. Home Assistant asks for the code.
2. The login is repeated with `"twoFactorCode"` and `"mobileApp": true`. The answer contains the token and a `userDevice`.
3. The device is stored in the config entry. Later logins send it to `/api/login-with-user-device` and need neither password nor code. If the answer contains a new `userDevice`, it replaces the stored one.
4. If the server no longer accepts the device (HTTP 401), Home Assistant asks for a new code. The integration does not repeat the login on its own, because each attempt can send another e-mail.

Removing the integration also removes the device from the Schulmanager account (`/api/delete-user-device`).

The device works like a password. It is stored in Home Assistant's configuration, as the password is, and is part of Home Assistant backups. It is never written to logs or diagnostics.

## What has been tested

| Case | Tested with |
| --- | --- |
| Login with one school | Live server and simulated server |
| Several schools, two-factor login | Simulated server only, based on the web app's requests and the experience of [MrIcemanLE/Schulmanager-homeassistant](https://github.com/MrIcemanLE/Schulmanager-homeassistant) |
