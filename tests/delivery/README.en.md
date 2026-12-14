# Delivery checks

[简体中文](README.md) · **English**
1. Follow the [environment guide](../../docs/environment.en.md) in a new checkout.
2. Run `docker compose --profile demo --profile app config --quiet` with local configuration.
3. Build the web app with `npm run frontend` from `frontend/`.
4. Run the [system checks](../system/README.en.md) on the release candidate.
5. Record the commit and the result of each demo scenario. Record any skipped external service and the credential or configuration it requires.

See [maintenance](../../docs/maintenance.en.md) for the release order and health checks.

## Check production Compose

Use a fresh checkout on an isolated Linux runner with Docker Compose,
Python 3.12, and Node.js 24. Install the browser dependencies in
`frontend/`. From the repository root, run the acceptance script.

```sh
cd frontend
npm ci
npx playwright install --with-deps chromium
cd ..
bash tests/delivery/check-compose.sh
```

The script generates demo settings and creates a temporary Compose project.
It builds the production images and checks the gateway, the evaluation service, the sample
order query and sync, the SAP fixture, and the browser walkthrough. It
removes the temporary project's containers and volumes when it exits.
Set `VECTOR_DELIVERY_CHECK_PUBLIC_WEB=1` to also verify a real Agent tool
call to the public IANA reference page. This check requires public DNS
resolution and HTTPS access from the API container.

## Browser check on a host installation

Start an isolated gateway, Vector API, worker, and the evaluation service with the
[source build instructions](../../docs/environment.en.md#run-a-source-build).
Enable local registration. The check creates one account and one knowledge
base in the test database.
Install Chromium after `npm ci` in `frontend/`, then run the check from the
repository root. Pass the gateway origin as an argument if its port differs
from 3080.

```sh
cd frontend
npx playwright install chromium
cd ..
node tests/delivery/check-web.cjs http://127.0.0.1:3080
```

The check signs in through the browser and verifies the recovery entry,
conversation sidebar, knowledge base creation, document publishing, and
the evaluation service navigation.

To verify model selection, chat streaming, and history after reload, start
the local demo model. From `backend/`, run
`uv run python demo/demo_model_gateway.py --port 18990`.
Pass the model URL as the second argument from the repository root.

```sh
node tests/delivery/check-web.cjs http://127.0.0.1:3080 http://127.0.0.1:18990/v1
```

If the [orders fixture](../../examples/README.en.md#connect-the-example-database)
is available on loopback from the Vector API, pass its PostgreSQL port as
the third argument. The check probes the fixture and saves its read-only
connection in the test account.

```sh
node tests/delivery/check-web.cjs http://127.0.0.1:3080 http://127.0.0.1:18990/v1 55433
```
