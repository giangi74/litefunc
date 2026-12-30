[LiteFunc](../README.md) · [Italiano](proxy.it.md)

# From another computer

`compose.yaml` opens ports 8080 and 8081 only on the computer where LiteFunc runs. To get there from outside you need a proxy, that is a program on the same server that receives the requests from the Internet, takes care of HTTPS and passes them to LiteFunc. This is the configuration for [Caddy](https://caddyserver.com), which gets the certificates by itself, tried with version 2.11:

```caddyfile
{
	log {
		format filter {
			request>headers>X-Litefunc-Token delete
		}
	}
}

litefunc.example.com {
	@console path /console /console/* /api/languages
	@token {
		path /api/*
		header X-LiteFunc-Token *
	}
	handle @console {
		reverse_proxy localhost:8081
	}
	handle @token {
		reverse_proxy localhost:8081
	}
	respond 404
}

functions.example.com {
	reverse_proxy localhost:8080
}
```

1. Choose two names and make them point to the server: one for the console and the API, which goes to port 8081, one for the functions, which goes to 8080. With only one, a page produced by a function would have the same address as the console and, if the function sets a `Content-Security-Policy` of its own, could take its token. Besides, the deployments called `api` or `console` would not answer.
2. Put the configuration in the `Caddyfile`, with your names in place of `litefunc.example.com` and `functions.example.com`, and reload Caddy. Ports 80 and 443 of the server must be open.
3. Start LiteFunc with `LITEFUNC_FUNCTIONS_URL=https://functions.example.com`, on the same line as the start command or in the `.env` file next to `compose.yaml`. It is optional: it only says which address the console shows and copies for the functions, not who can call them. You can also write it later, in **Settings and maintenance**.
4. Open `https://litefunc.example.com/console`. Log in with a management token, such as the one of [Getting started](../README.md#getting-started). The page remembers it until you close the tab; **Log out** forgets it, but does not revoke it.

**Without a token the API does not answer**, whatever address the request comes from. The rule `header X-LiteFunc-Token *` is one more defence: it already stops those requests in the proxy.

**With another proxy** you need the same things: HTTPS and two names, that of the console to port 8081 and that of the functions to 8080. Then check that the logs do not contain that header.

**The tokens in the logs of Caddy.** The first block keeps them out. Without it Caddy writes them in clear: at every request if you turn on `log`, and also by itself when LiteFunc does not answer. The block must be at the beginning, and there can be only one: if your `Caddyfile` already has one, add the `log` part there, or only `format filter` if there is a `log` already.

That block, though, does not apply to a site that has a `log` with settings of its own, for example to write to a file. There the filter must be repeated:

```
	log {
		output file /var/log/caddy/litefunc.log
		format filter {
			request>headers>X-Litefunc-Token delete
		}
	}
```

## A name for each function

Normally a function is called with the name of the deployment and its own, as in `https://functions.example.com/demo/hello`. To give it a name all of its own, such as `https://hello.example.com/`, add a site to the proxy: nothing changes in LiteFunc. The name can be different from that of the function, and must point to the server: in the DNS one `*.example.com` record covers them all.

With **Caddy**:

```caddyfile
hello.example.com {
	rewrite * /demo/hello{path}
	reverse_proxy localhost:8080
}
```

If each name is that of its function, one block is enough for all of them: list the names in the first line, separated by commas, and write `rewrite * /demo/{labels.2}{path}`. `{labels.2}` is the third word from the right, here `hello`: with a longer domain, such as `hello.shop.example.com`, it becomes `{labels.3}`.

With **nginx**:

```nginx
server {
	listen 443 ssl;
	server_name hello.example.com;
	ssl_certificate /etc/letsencrypt/live/hello.example.com/fullchain.pem;
	ssl_certificate_key /etc/letsencrypt/live/hello.example.com/privkey.pem;
	client_max_body_size 20m;

	location / {
		proxy_pass http://127.0.0.1:8080/demo/hello/;
		proxy_set_header Host $host;
	}
}
```

With **Apache**, which must have the modules `ssl`, `proxy` and `proxy_http`:

```apache
<VirtualHost *:443>
	ServerName hello.example.com
	SSLEngine on
	SSLCertificateFile /etc/letsencrypt/live/hello.example.com/fullchain.pem
	SSLCertificateKeyFile /etc/letsencrypt/live/hello.example.com/privkey.pem

	ProxyPreserveHost On
	ProxyPass / http://127.0.0.1:8080/demo/hello/
</VirtualHost>
```

With nginx and Apache the slash after `hello`, at the end of the address, is needed. The certificates are obtained separately, for example with [Certbot](https://certbot.eff.org); Caddy, instead, does it by itself.

- **The path.** `https://hello.example.com/2026` gets to the function with `event.path` equal to `/2026`. With the name alone it is `/`, and not empty.
- **Tokens, console and API.** A protected function still asks for the token. These names lead only to that function, never to the console or the API.
- **Chains** accept nothing after the name, not even a slash. With Caddy write `rewrite * /demo/chain-name`. With nginx write `location = /` and remove the slash at the end of `proxy_pass`. With Apache, in place of `ProxyPass`, put `ProxyPassMatch "^/()$" "http://127.0.0.1:8080/demo/chain-name$1"`: without the empty parentheses and `$1` Apache adds the slash.
- **The names it does not know.** Caddy answers only to the names listed. nginx and Apache give the others to the first site they find, which can be that of a function: if you want to refuse them, put before it one that passes nothing to LiteFunc. With nginx `server { listen 443 ssl default_server; ssl_reject_handshake on; }` is enough.
- **The limits of nginx.** Without `client_max_body_size` it refuses requests above 1 MB: `20m` is the initial limit of a function, raise it if its `max_request` is higher. It waits 60 seconds for an answer: for a slower function add `proxy_read_timeout`. With Apache the wait is changed with `ProxyTimeout`.
- **The long address** goes on working, and is the one that the console shows and copies.
