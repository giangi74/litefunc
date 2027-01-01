[LiteFunc](../README.md) · [Italiano](tokens.it.md)

# Tokens and public functions

You create and revoke tokens on the **Tokens** page of the console, and send them in the `X-LiteFunc-Token` header. A token can have six permissions:

| Permission | What it allows | Is it a real limit? |
| --- | --- | --- |
| `call` | Calling the functions and chains that are online | Yes |
| `read` | Reading code, tests, versions, deployments, logs and statistics; never the values of variables | Yes |
| `deploy` | Publishing the existing draft; creating, testing and activating deployment versions | Yes, but it runs code written by others with the deployment's variables: if that code returns them or writes them to the log, they can be read |
| `secrets` | Reading and changing variables and their groups | Yes, if function isolation is active. Anyone who can change variables can run commands, but only inside that project |
| `write` | Changing, running and deleting functions, chains and tests; uploading zips; deleting deployments | Yes, if function isolation is active. Anyone who can write code can run it, and can therefore also read that project's variables |
| `monitor` | Reading the state of LiteFunc for a monitoring system, and nothing else | Yes. It reveals the names of projects, deployments, functions and chains |

- If the Monitor says that isolation is **not** active, `secrets` and `write` give access to everything, even if granted on a single project. Even when it is active, there are still some ways out of the project: see [Known limits](limits.md).
- Each permission applies to all projects, to a single project or, for `call` and `deploy`, to a single deployment: `shop/live` but not `shop/prova`. `monitor` applies only to all projects.
- `deploy`, `secrets` and `write` include `read` on the project. None of them includes `call`. A token with `read` on all projects can already read the state, even without `monitor`.
- The secret is shown only once. `data/tokens.json` holds only its hash, from which the secret cannot be recovered.
- Revoking a token takes effect on the next request. To revoke all tokens at once, delete `data/tokens.json`.
- A revoked token disappears from the list, but what it did stays on the **Activity** page, with its name and ID, for 12 months plus the current one. Only a management token can read that page.
- The **Log** shows the name of the token that made each call, and anyone with `read` on the project can see it. It is kept for as long as the call.
- Only a management token can turn debugging on and off for a function, and read and delete the recordings; each of these actions leaves a line in **Activity**. Anyone with `read` on the project can see that debugging is on, until when, and how many calls it has recorded, but not the recordings.
- Create one token for each person and one for each program, with a name you recognise: LiteFunc knows which token did something, not who was using it.

**Public functions.** Without a token, a function returns 401, even to calls from the computer where it runs. To let it respond to anyone, choose **Anyone** in the Settings tab, under **Who can call it**, or write `public: true` in `function.yaml` or in the chain file. The setting is part of the version: it takes effect after you publish and activate.

**Errors.** Callers whose token has `call` see everything: exception, file, line and chain step. Everyone else gets a generic message and the call ID, which you can use to find the call in the Log tab. However, messages written with `InvalidData` and `Failure`, and those from `event.param`, `event.json` and `event.file`, reach everyone.

With a token you can also control all of LiteFunc from a script, for example to put changes online: the addresses and an example are in the guide, under **Control LiteFunc from a program**.

**Zabbix.** You can monitor LiteFunc with Zabbix 8.0: it alerts you if LiteFunc is down, if a function fails or does not start on schedule, or if the disk is filling up. The template to import and the steps are in the guide, under **Connect Zabbix**.
