[LiteFunc](../README.md) · [Italiano](tokens.it.md)

# Tokens and public functions

You create and revoke a token in the **Tokens** page of the console, and send it in the `X-LiteFunc-Token` header. It can have six permissions:

| Permission | What it allows | Is it a real limit? |
| --- | --- | --- |
| `call` | Calling the functions and the chains in service | Yes |
| `read` | Reading code, tests, versions, deployments, logs and statistics; never the values of the variables | Yes |
| `deploy` | Publishing the draft that is already there; creating, trying and activating versions of the deployments | Yes, but it runs code written by others with the variables of the deployment: if that code returns them or writes them to the log, they can be read |
| `secrets` | Reading and changing the groups of variables and the metagroups | Yes, if function isolation is active. Whoever changes the variables can make commands run, but only inside that project |
| `write` | Changing, trying and deleting functions, chains and tests; uploading zips; deleting deployments | Yes, if function isolation is active. Whoever writes the code can run it, and so also reads the variables of that project |
| `monitor` | Reading the state of LiteFunc for a monitoring system, and nothing else | Yes. Whoever has it sees the names of projects, deployments, functions and chains |

- If the Monitor says that the isolation is **not** active, `secrets` and `write` lead to everything, even if given on a single project. If it is active there are still some ways out of the project: they are in [Known limits](limits.md).
- Each permission applies to all the projects, to a single one or, for `call` and `deploy`, to a single deployment: `shop/live` and not `shop/prova`. `monitor` applies only to all the projects.
- `deploy`, `secrets` and `write` include `read` on the project. None includes `call`. Whoever has `read` on all the projects can already read the state, even without `monitor`.
- The secret is shown only once. `data/tokens.json` holds only its hash, from which the secret cannot be worked out.
- Revoking applies from the next request. To revoke them all together, delete `data/tokens.json`.
- A revoked token is no longer in the list, but what it did stays in the **Activity** page, with its name and its identifier, for 12 months besides the current one. Only a management token can read that page.
- The **Log** has the name of the token that called, and whoever has `read` on the project sees it. It stays there as long as the call.
- Only a management token turns the debug of a function on and off, reads the recordings and deletes them, and each time a line stays in **Activity**. Whoever has `read` on the project sees that it is on, until when and how many calls it has recorded, not the recordings.
- Create one for each person and one for each program, with a name you recognise: LiteFunc knows which token did something, not who was using it.

**Public functions.** Without a token a function answers 401, even from the computer where it runs. To let it answer anyone choose **Anyone** in the Settings tab, under **Who can call it**, or write `public: true` in `function.yaml` or in the file of the chain. It is part of the version: it applies after you publish and activate.

**Errors.** Whoever sends a token with `call` sees everything: exception, file, line and step of the chain. The others get a generic message and the number of the call, to find it again in the Log tab. The messages written with `InvalidData` and `Failure`, and those of `event.param`, `event.json` and `event.file`, reach anyone instead.

With a token you can also control all of LiteFunc from a script, for example to release changes: the addresses and an example are in the guide, under **Control LiteFunc from a program**.

**Zabbix.** LiteFunc can be watched with Zabbix 8.0: it warns if LiteFunc is off, if a function fails or does not start on schedule, or if the disk fills up. The template to import and the steps are in the guide, under **Connect Zabbix**.
