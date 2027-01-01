[LiteFunc](../README.md) · [Italiano](proxy.it.md)

# From another computer

`compose.yaml` opens ports 8080 and 8081 only on the computer where LiteFunc runs. To reach it from outside you need a proxy, a program on the same server that receives requests from the Internet, handles HTTPS and passes them on to LiteFunc. This is the configuration for [Caddy](https://caddyserver.com), which obtains its certificates automatically, tested with version 2.11:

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

1. Choose two names and point them to the server: one for the console and the API, which goes to port 8081, and one for the functions, which goes to 8080. With a single name, a page produced by a function would share its address with the console and, if the function sets its own `Content-Security-Policy`, could steal your token. Also, deployments called `api` or `console` would not respond.
2. Put the configuration in the `Caddyfile`, replacing `litefunc.example.com` and `functions.example.com` with your names, and reload Caddy. Ports 80 and 443 of the server must be open.
3. Start LiteFunc with `LITEFUNC_FUNCTIONS_URL=https://functions.example.com`, on the same line as the start command or in the `.env` file next to `compose.yaml`. This is optional: it only sets the address that the console shows and copies for the functions, not who can call them. You can also set it later, in **Settings and maintenance**.
4. Open `https://litefunc.example.com/console`. Log in with a management token, such as the one from [Getting started](../README.md#getting-started). The page remembers it until you close the tab; **Log out** makes the page forget it, but does not revoke it.

**Without a token the API does not respond**, whatever address the request comes from. The rule `header X-LiteFunc-Token *` is an extra layer of defense: it stops those requests at the proxy.

**With another proxy** you need the same things: HTTPS and two names, one for the console on port 8081 and one for the functions on 8080. Then check that the proxy's logs do not contain that header.

**Tokens in Caddy's logs.** The first block keeps them out. Without it, Caddy writes them in plain text: on every request if you turn on `log`, and also on its own whenever LiteFunc does not respond. The block must be at the beginning of the file, and there can be only one: if your `Caddyfile` already has one, add the `log` part to it, or only `format filter` if it already has a `log`.

However, that block does not apply to a site that has its own `log` settings, for example to write to a file. There you must repeat the filter:

```
	log {
		output file /var/log/caddy/litefunc.log
		format filter {
			request>headers>X-Litefunc-Token delete
		}
	}
```

## A name for each function

Normally you call a function with the name of its deployment and its own name, as in `https://functions.example.com/demo/hello`. To give it a name of its own, such as `https://hello.example.com/`, add a site to the proxy: nothing changes in LiteFunc. The name can be different from the function's, and must point to the server: in the DNS, one `*.example.com` record covers them all.

With **Caddy**:

```caddyfile
hello.example.com {
	rewrite * /demo/hello{path}
	reverse_proxy localhost:8080
}
```

If each name matches its function, one block is enough for all of them: list the names on the first line, separated by commas, and write `rewrite * /demo/{labels.2}{path}`. `{labels.2}` is the third word from the right, here `hello`: with a longer domain, such as `hello.shop.example.com`, it becomes `{labels.3}`.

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

With **Apache**, which needs the `ssl`, `proxy` and `proxy_http` modules:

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

With nginx and Apache, the slash after `hello` at the end of the address is required. You obtain the certificates separately, for example with [Certbot](https://certbot.eff.org), while Caddy does it for you.

- **The path.** `https://hello.example.com/2026` reaches the function with `event.path` equal to `/2026`. With the name alone it is `/`, not empty.
- **Tokens, console and API.** A protected function still requires a token. These names lead only to that function, never to the console or the API.
- **Chains** accept nothing after the name, not even a slash. With Caddy, write `rewrite * /demo/chain-name`. With nginx, write `location = /` and remove the slash at the end of `proxy_pass`. With Apache, instead of `ProxyPass`, use `ProxyPassMatch "^/()$" "http://127.0.0.1:8080/demo/chain-name$1"`: without the empty parentheses and `$1`, Apache adds the slash.
- **Unknown names.** Caddy responds only to the names listed. nginx and Apache send any other name to the first site they find, which could be a function's: to reject them, put a site that passes nothing to LiteFunc before it. With nginx, `server { listen 443 ssl default_server; ssl_reject_handshake on; }` is enough.
- **nginx limits.** Without `client_max_body_size`, nginx rejects requests over 1 MB: `20m` is the default limit of a function, so raise it if the function's `max_request` is higher. It waits 60 seconds for a response: for a slower function, add `proxy_read_timeout`. With Apache, you change the wait with `ProxyTimeout`.
- **The long address** keeps working, and is the one that the console shows and copies.
