#!/bin/sh
# Run once before the service and the worker start (compose service `init`).
#
#   1. the engine's tables      (python -m prooflayer.store upgrade)
#   2. the service's tables     (python -m prooflayer_cloud migrate)
#   3. the first admin account, when PROOFLAYER_ADMIN_EMAIL is set
#
# All three can be run again on every start: a migration that is already there is skipped,
# and `create-admin` changes nothing when that admin exists. It REFUSES (and so stops the
# start) when the email belongs to an account that is not an admin: see
# docs/cloud/DEBUGGING-NOTES.md note 5 for why it must not "promote" it.
set -eu

# The database URL holds the password, so the output of this command is not printed.
python -m prooflayer.store upgrade "$PROOFLAYER_CLOUD_DATABASE_URL" > /dev/null
echo "the engine's tables are up to date"

python -m prooflayer_cloud migrate

if [ -n "${PROOFLAYER_ADMIN_EMAIL:-}" ]; then
  # The password is read from PROOFLAYER_CLOUD_ADMIN_PASSWORD by the command itself; it is
  # never an argument (arguments show in the process list).
  python -m prooflayer_cloud create-admin "$PROOFLAYER_ADMIN_EMAIL"
else
  echo "PROOFLAYER_ADMIN_EMAIL is not set: no admin account was made"
fi
