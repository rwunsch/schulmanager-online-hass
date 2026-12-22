# Sign in with a school account (single sign-on)

> **EXPERIMENTAL — UNTESTED against real single sign-on schools.** The flow
> below follows the reverse-engineered behaviour documented by
> [MichelFR/ha-schulmanager-online](https://github.com/MichelFR/ha-schulmanager-online)
> (MIT) and is tested only against a simulated server. Please report whether
> it works for your school, without posting the address you pasted.

Some schools have no Schulmanager password: you sign in through **IServ**,
**Office 365 / Microsoft**, **ID-Broker** (e.g. city school networks),
**VIDIS** or **logoDIDACT**. Home Assistant cannot show those sign-in pages,
so you sign in in your browser and hand Home Assistant the result.

## Setup

1. **Settings → Devices & services → Add integration → Schulmanager Online**.
2. Choose **School account / single sign-on (experimental)**.
3. Enter the name or town of your school (recommended) and pick it from the
   list. The integration asks Schulmanager which sign-in methods the school
   offers and shows a direct link for each. You can leave the field empty and
   use the general page `https://login.schulmanager-online.de` instead.
4. Open the link in a browser, sign in with your school account.
5. After the sign-in, copy the **full address** from the address bar. It
   contains `#userdevice=…`. Paste it into the dialog.
6. Choose the options as usual. The entry is called **Schulmanager (SSO)**.

If the address after signing in on the general page has no `#userdevice=`,
go back and search for your school: the direct links add `mobile-app=true`,
which (per the reference project) makes Schulmanager end on that address
instead of opening the web app. Whether the general page does the same is
**not known**.

**Keep the address private.** It contains a remembered device that grants
access to the account, like a password. Home Assistant stores only the device,
never the address, and never writes either to the log. You can remove the
device in Schulmanager's account settings at any time; removing the
integration removes it too.

## How it works

| Step | Detail |
| --- | --- |
| School search | `find-schools` through `/api/calls` without a session |
| Sign-in methods | Probes `get-sso-provider` (IServ/Office 365), `get-id-broker-kc-idp-hint`, `get-vidis-idp-hint`, `get-logodidact-school-id`, each with `{institutionId}`; a non-empty answer offers that method |
| Links | `/oidc/{id}`, `/id-broker?kc_idp_hint=…`, `/sso/vidis?vidis_idp_hint=…&institution_id={id}`, `/logodidact-sso/{schoolId}/-`, each with `mobile-app=true` |
| Pasted address | The part after `userdevice=` is URL-decoded (up to three times) and read as JSON. Base64-encoded JSON, only the fragment, or the JSON itself are accepted too |
| Login | `POST /api/login-with-user-device` with the device, the same call the two-factor login uses for its remembered device |
| Stored entry | `email` and `password` empty, `auth_method: sso`, one school with its `device` |

Renewal works like for a two-factor device: when Schulmanager hands out a new
device, it is stored. An SSO entry never sends a password login: a client
without a password raises "credentials rejected" instead of calling
`/api/login`. So a revoked or expired device starts **reauthentication**,
which asks for a new address (no password field). **Reconfigure** does the
same, for example to switch to a fresh device; the replaced device is removed
from the account. A sign-in that belongs to a different Schulmanager account
is refused there.

## Verified and unverified

| Statement | Status |
| --- | --- |
| Probe names, sign-in URLs, `mobile-app=true`, URL-encoded JSON after `#userdevice=` | Taken from the reference project's code and API notes; not checked against the live server here |
| Base64 variant of the fragment | Assumed; accepted defensively only |
| `/api/login-with-user-device` accepts a device from an SSO sign-in | Per the reference project; the call itself is the one this integration already uses for two-factor devices |
| Several schools under one SSO sign-in | Not supported: one device belongs to one school account. Add one entry per school account |
| Answer shape of `find-schools` (`id`, `name`, `zipcode`, `city`) | Per the reference project's tests |
