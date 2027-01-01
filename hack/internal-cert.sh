#!/usr/bin/env bash
# Issue the cluster's default TLS certificate: one private leaf for both zones,
# `*.kub.internal` — the zone every route serves — and `*.kub.local`, which stays
# in the SAN until the wildcard redirect leaves its soak. With `--host`, a leaf
# for a machine that is not the cluster.
#
# Traefik serves `kube-system/local-cert` (through the default TLSStore) to any
# `websecure` router that sets neither `secretName` nor `certResolver`. A `.local`
# name can never hold a publicly trusted certificate — the CA/Browser Forum banned
# public CAs from issuing for internal names in 2015 — so this is a private CA.
# The root it prints has to be installed on each client once; after that, renewals
# signed by the same root need no client action.
#
#   hack/internal-cert.sh                first run: create the CA, sign a leaf
#   hack/internal-cert.sh                later run: reuse the CA, sign a fresh leaf
#   hack/internal-cert.sh --force-ca     new CA — every client must re-install it
#   hack/internal-cert.sh --out DIR      where to write (default: below)
#   hack/internal-cert.sh --host NAME    a leaf for one host that is not the
#                                        cluster's; same CA, its own name and key
#   hack/internal-cert.sh --host NAME --alt NAME
#                                        add a DNS name to that leaf's SAN;
#                                        repeat --alt for more than one
#
# Nothing here is committed: keys never enter the repository. Replacing the Secret
# takes effect at once, without a Traefik restart, but the command depends on the
# type already there: a `kubernetes.io/tls` object is patched in place and stays
# served throughout, while an `Opaque` one is deleted and recreated, because a
# Secret's `type` field is immutable and `kubectl apply` fails with "field is
# immutable". The script reads the live type and prints the matching procedure.
#
# Why this script exists: `kube-system/local-cert` was last signed by hand with
# mkcert and expired on 2026-05-06, which went unnoticed for ten months, and the
# CA that could have renewed it is gone (only its certificate survived). Run this
# again before the date it prints; the `local-cert` expiry is a candidate for a
# Prometheus rule.
#
# **Back up `local-ca-key.pem`.** It is the one file here whose loss costs real
# work: without it no renewal is possible, and a new root has to be installed on
# every client again. A password manager entry is the right place; the full
# procedure, including the restore drill, is docs/runbooks/internal-ca.md.
set -euo pipefail

OUT="${HOME}/.config/secrets/kub-local"
FORCE_CA=0
HOST_NAME=""
ALT_NAMES=()
CA_DAYS=3650
LEAF_DAYS=730
# One label only: `*.kub.internal` covers calibre.kub.internal, not
# a.b.kub.internal — and the same holds for the `*.kub.local` name the redirect
# still answers.
SAN="DNS:*.kub.internal,DNS:*.kub.local,DNS:*.app.local,DNS:localhost,IP:127.0.0.1"

while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="${2:?--out needs a directory}"; shift 2 ;;
    --force-ca) FORCE_CA=1; shift ;;
    --host) HOST_NAME="${2:?--host needs a name}"; shift 2 ;;
    --alt) ALT_NAMES+=("${2:?--alt needs a name}"); shift 2 ;;
    -h|--help) awk 'NR > 1 && /^#/ { sub(/^# ?/, ""); print; next } NR > 1 { exit }' "${BASH_SOURCE[0]}"; exit 0 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done

if [ "${#ALT_NAMES[@]}" -gt 0 ] && [ -z "$HOST_NAME" ]; then
  echo "--alt needs --host: only a host leaf takes a second name" >&2
  exit 2
fi

# A name goes into the extension file openssl signs, so it has to be one: a
# comma would add an entry, a space would break the file.
valid_name() {
  [[ "$1" =~ ^[A-Za-z0-9][A-Za-z0-9._-]*$ ]]
}
if [ -n "$HOST_NAME" ] && ! valid_name "$HOST_NAME"; then
  echo "\"$HOST_NAME\" is not a name: letters, digits, dot, dash and underscore only" >&2
  exit 2
fi
if [ "${#ALT_NAMES[@]}" -gt 0 ]; then
  for alt in "${ALT_NAMES[@]}"; do
    if ! valid_name "$alt"; then
      echo "\"$alt\" is not a name: letters, digits, dot, dash and underscore only" >&2
      exit 2
    fi
  done
fi

command -v openssl >/dev/null || { echo "openssl is required" >&2; exit 1; }

umask 077
mkdir -p "$OUT"
cd "$OUT"

CA_KEY="local-ca-key.pem"
CA_CRT="local-ca.pem"
LEAF_KEY="kub.local-key.pem"
LEAF_CRT="kub.local.pem"
LEAF_CSR="leaf.csr"

# Sign one leaf with the CA in this directory. $1 is the common name, $2 the
# subjectAltName list, $3 and $4 the certificate and key to write. One function
# for both leaves because the extensions are the whole contract, and a host leaf
# that drifted from the cluster one would be a second recipe to get wrong.
sign_leaf() {
  local cn="$1" san="$2" crt="$3" key="$4"

  openssl req -new -newkey rsa:2048 -sha256 -nodes \
    -keyout "$key" -out "$LEAF_CSR" \
    -subj "/CN=$cn" >/dev/null 2>&1

  cat > leaf.ext <<EOF
basicConstraints=critical,CA:FALSE
keyUsage=critical,digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
subjectAltName=$san
authorityKeyIdentifier=keyid,issuer
subjectKeyIdentifier=hash
EOF

  openssl x509 -req -in "$LEAF_CSR" -CA "$CA_CRT" -CAkey "$CA_KEY" \
    -CAcreateserial -days "$LEAF_DAYS" -sha256 -extfile leaf.ext \
    -out "$crt" >/dev/null 2>&1

  # OpenSSL 3 writes the serial next to the CA as local-ca.srl (the older
  # local-ca.pem.srl is removed too, so a leftover from either naming goes).
  rm -f "$LEAF_CSR" leaf.ext "${CA_CRT%.pem}.srl" "$CA_CRT".srl 2>/dev/null || true
  chmod 600 "$key" "$CA_KEY"
  chmod 644 "$crt" "$CA_CRT"
}

# A host leaf: same root, one name, its own key. It never touches the cluster's
# `*.kub.local` pair, so issuing one cannot break a route that already works.
if [ -n "$HOST_NAME" ]; then
  if [ ! -f "$CA_KEY" ] || [ ! -f "$CA_CRT" ]; then
    echo "$OUT holds no CA: run this script once without --host first" >&2
    exit 1
  fi
  HOST_CRT="$HOST_NAME.pem"
  HOST_KEY="$HOST_NAME-key.pem"
  # A service may answer on more than one name — Pi-hole does, on its own and
  # on FTL's default domain — so the leaf vouches for every name it is given.
  host_san="DNS:$HOST_NAME"
  for alt in "${ALT_NAMES[@]}"; do
    host_san="$host_san,DNS:$alt"
  done
  echo "==> reusing the existing CA: $OUT/$CA_CRT"
  echo "==> signing the leaf for: $HOST_NAME"
  sign_leaf "$HOST_NAME" "$host_san" "$HOST_CRT" "$HOST_KEY"

  echo
  echo "leaf   : $OUT/$HOST_CRT"
  openssl x509 -in "$HOST_CRT" -noout -subject -dates -ext subjectAltName | sed 's/^/         /'
  echo "root   : $OUT/$CA_CRT   (the root every client already trusts)"
  echo
  echo "==> put the files on the host that serves the name (never in git or chat):"
  printf '    ssh vronteix@<host> mkdir -p ~/dockers/certs\n    scp %s/%s vronteix@<host>:~/dockers/certs/\n    scp %s/%s vronteix@<host>:~/dockers/certs/\n' \
    "$OUT" "$HOST_CRT" "$OUT" "$HOST_KEY"
  case "$HOST_NAME" in
    vpn-*)
      echo "    the VPN panel reads certs/tls.pem and certs/tls-key.pem: rename"
      echo "    the pair above to those two names"
      ;;
    pihole-*)
      echo "    this leaf has to carry pi.hole too: mint it with --alt pi.hole,"
      echo "    or FTL reports CERTIFICATE_DOMAIN_MISMATCH at every start"
      echo "    Pi-hole reads one combined PEM from webserver.tls.cert:"
      printf '      cat certs/%s certs/%s > certs/pihole.pem\n' "$HOST_CRT" "$HOST_KEY"
      ;;
    *)
      echo "    both recipes are in docs/runbooks/internal-ca.md"
      ;;
  esac
  echo "    (the copy in ~/dockers is what 'backup' carries off the host)"
  exit 0
fi

if [ -f "$CA_KEY" ] && [ "$FORCE_CA" = 0 ]; then
  echo "==> reusing the existing CA: $OUT/$CA_CRT"
  echo "    (signing a new leaf with the same root keeps every client working;"
  echo "     --force-ca makes a new root that each client must re-install)"
else
  echo "==> creating a new CA: $OUT/$CA_CRT"
  openssl req -x509 -newkey rsa:3072 -sha256 -days "$CA_DAYS" -nodes \
    -keyout "$CA_KEY" -out "$CA_CRT" \
    -subj "/O=ashulab internal/CN=ashulab internal CA" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -addext "subjectKeyIdentifier=hash" >/dev/null 2>&1
fi

echo "==> signing the leaf for: ${SAN#DNS:}"
sign_leaf "kub.local" "$SAN" "$LEAF_CRT" "$LEAF_KEY"

echo
echo "leaf   : $OUT/$LEAF_CRT"
openssl x509 -in "$LEAF_CRT" -noout -subject -dates -ext subjectAltName | sed 's/^/         /'
echo "root   : $OUT/$CA_CRT   (install this once on every client)"
echo
# The type in place decides the replacement: patching a `kubernetes.io/tls` object
# leaves it served throughout, while an `Opaque` one has to go, because a Secret's
# `type` is immutable. An unreadable answer, or no Secret at all, reads as empty and
# the create is printed alone; the note then says which case is which.
SECRET_TYPE="$(kubectl -n kube-system get secret local-cert -o jsonpath='{.type}' 2>/dev/null || true)"

echo "==> replace the Secret (Traefik reloads it without a restart):"
case "$SECRET_TYPE" in
  kubernetes.io/tls)
    printf '    kubectl -n kube-system create secret tls local-cert --save-config \\\n      --cert=%s/%s --key=%s/%s \\\n      --dry-run=client -o yaml | kubectl apply -f -\n' \
      "$OUT" "$LEAF_CRT" "$OUT" "$LEAF_KEY"
    echo "    (in place: the Secret already is kubernetes.io/tls, so this patches its data"
    echo "     and never deletes it)"
    ;;
  *)
    printf '    kubectl -n kube-system delete secret local-cert --ignore-not-found\n    kubectl -n kube-system create secret tls local-cert --save-config \\\n      --cert=%s/%s --key=%s/%s\n' \
      "$OUT" "$LEAF_CRT" "$OUT" "$LEAF_KEY"
    if [ -n "$SECRET_TYPE" ]; then
      echo "    (delete then create: the existing Secret is $SECRET_TYPE, not kubernetes.io/tls,"
      echo "     and a Secret's type is immutable)"
    else
      echo "    (delete then create: no local-cert found, or kubectl could not read it — the"
      echo "     delete is a no-op when it is absent, and a type is immutable when it is not)"
    fi
    ;;
esac
echo
echo "==> verify what the cluster now offers:"
printf '    openssl s_client -connect 192.168.1.46:443 -servername calibre.kub.internal \\\n      </dev/null 2>/dev/null | openssl x509 -noout -issuer -dates\n'
