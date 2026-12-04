import contextlib
import hashlib
import ipaddress
import json
import os
import sys
import tempfile
import time

if os.name == "nt":
    import msvcrt
else:
    import fcntl


# Tempo massimo per cui una prenotazione non ancora confermata su Azure resta valida.
# Serve a scartare prenotazioni "orfane" lasciate da run terraform falliti/interrotti.
RESERVATION_TTL_SECONDS = 900


def find_next_available_cidr(used_cidrs: list[str], desired_subnet_size: str, starting_cidr: str) -> str:
    """
    Trova il primo CIDR disponibile non in conflitto con quelli esistenti.

    Args:
        used_cidrs: Lista di CIDR già in uso (es. ["10.0.0.0/24", "10.0.1.0/24"])
        desired_subnet_size: Dimensione della subnet desiderata (es. "/24" o "/28")

    Returns:
        str: Il primo CIDR disponibile con la dimensione richiesta
    """
    # Converti la dimensione della subnet in un intero (es. "/24" -> 24)
    desired_prefix = int(desired_subnet_size)

    # Converti tutti i CIDR in uso in oggetti IPv4Network
    used_networks = [ipaddress.IPv4Network(cidr) for cidr in used_cidrs]

    # Parti da un range IP privato standard (10.0.0.0/8)
    start_network = ipaddress.IPv4Network(starting_cidr)

    # Itera attraverso tutte le possibili subnet della dimensione desiderata
    for candidate in start_network.subnets(new_prefix=desired_prefix):
        # Verifica se la subnet candidata si sovrappone con qualche rete esistente
        is_overlapping = any(
            candidate.overlaps(used_network)
            for used_network in used_networks
        )

        if not is_overlapping:
            return str(candidate), str(candidate[4]), str(candidate[-2])  # Restituisci il CIDR disponibile e i primi/ultimi IP utilizzabili (esclude ip riservati da Azure)

    raise ValueError("Nessun CIDR disponibile trovato nel range specificato")


def _ledger_paths(vnet_id: str) -> tuple[str, str]:
    # Chiave stabile per vnet, cosi' invocazioni concorrenti sulla stessa vnet
    # (es. piu' subnet creati nello stesso apply) condividono lock e prenotazioni.
    key = hashlib.sha256(vnet_id.encode("utf-8")).hexdigest()[:16]
    tmp_dir = tempfile.gettempdir()
    return (
        f"{tmp_dir}/tf_subnet_finder_{key}.lock",
        f"{tmp_dir}/tf_subnet_finder_{key}.json",
    )


@contextlib.contextmanager
def _locked(lock_path: str):
    # Windows has no fcntl.flock, so msvcrt.locking is used instead, byte-range
    # locking on the first byte of the file (which must exist before locking it).
    with open(lock_path, "a+b") as lock_file:
        if os.name == "nt":
            lock_file.seek(0, 2)
            if lock_file.tell() == 0:
                lock_file.write(b"\0")
                lock_file.flush()
            lock_file.seek(0)
            while True:
                try:
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.1)
            try:
                yield
            finally:
                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl.flock(lock_file, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(lock_file, fcntl.LOCK_UN)


def _load_reservations(ledger_path: str) -> list[dict]:
    try:
        with open(ledger_path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return []


def _save_reservations(ledger_path: str, reservations: list[dict]) -> None:
    with open(ledger_path, "w") as f:
        json.dump(reservations, f)


def _reserve_cidr(vnet_id: str, used_cidrs: list[str], desired_prefix: str, starting_cidr: str):
    lock_path, ledger_path = _ledger_paths(vnet_id)

    with _locked(lock_path):
        now = time.time()
        reservations = _load_reservations(ledger_path)

        # scarta le prenotazioni ormai confermate su Azure (gia' presenti in used_cidrs)
        # o troppo vecchie per essere ancora valide (run precedente abortito)
        reservations = [
            r for r in reservations
            if r["cidr"] not in used_cidrs and now - r["ts"] < RESERVATION_TTL_SECONDS
        ]

        all_used = used_cidrs + [r["cidr"] for r in reservations]
        cidr, first_ip, last_ip = find_next_available_cidr(all_used, desired_prefix, starting_cidr)

        reservations.append({"cidr": cidr, "ts": now})
        _save_reservations(ledger_path, reservations)

    return cidr, first_ip, last_ip


def main(query):
    used_cidrs = json.loads(query['used_cidrs'])
    target_cidr, first_ip, last_ip = _reserve_cidr(
        query['vnet_id'], used_cidrs, query['desired_prefix'], query['starting_cidr']
    )
    print('{"cidr": "' + target_cidr + '", "first": "' + first_ip + '", "last": "' + last_ip + '"}')


if __name__ == "__main__":
    input = sys.stdin.read()
    query = json.loads(input)
    main(query)
