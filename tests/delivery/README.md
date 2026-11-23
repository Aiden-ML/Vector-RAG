# Delivery checks

1. Follow the [environment guide](../../docs/environment.md) in a new checkout.
2. Run `docker compose --profile demo --profile app config --quiet` with local configuration.
3. Build the web app with `npm run frontend` from `frontend/`.
4. Run the [system checks](../system/README.md) on the release candidate.
5. Record the commit and the result of each demo scenario. Record any skipped external service and the credential or configuration it requires.

See [maintenance](../../docs/maintenance.md) for the release order and health checks.
