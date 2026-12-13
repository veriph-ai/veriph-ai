# Build a local store of court opinions

A local store lets veriph.ai check citations, years and quotations without sending anything to CourtListener. It is a single SQLite file built from CourtListener's public bulk data. With a store set, `veriph-ai check` keeps working when CourtListener is slow or down. It is also the setup the accuracy figures in the README were measured on.

The cost is size and time. Plan for these before you start:

- **Disk:** about 60 GB for the three downloads and over 250 GB for the finished store. Put both on a disk with at least 350 GB free.
- **Memory:** plan for at least 12 GB free. Our build from the full 2026-06-30 files peaked at about 12 GB of memory.
- **Time:** the downloads depend on your connection. Our build from the 2026-06-30 files took about 3 hours 40 minutes, most of it in the opinion step.

## What a store covers, and what it does not

- **Covers:** every opinion in the bulk export you build from, up to that export's date.
- **Does not cover:** opinions filed after the export date. With a store set, a citation the store lacks reads UNVERIFIED and is not looked up on CourtListener. A store from an export dated 2026-09-30 reads every case decided after it as unverified.
- **Refresh:** CourtListener publishes a new export from time to time. To refresh, build a new store from the newer files at a new path, then point `BEACON_LOCAL_STORE` at it. The builder never overwrites or resumes an existing store.
- **Your store is not ours.** veriph.ai's figures were measured on its own store, built from one export. A store from another export holds different cases, and about 1.1 million citation keys are claimed by more than one case. The builder loads the assignments of the measured store for those keys and reports how many it had to decide another way.

## 1. Download the three files

You need three files with the same export date in their names:

- `citations-YYYY-MM-DD.csv.bz2`
- `opinion-clusters-YYYY-MM-DD.csv.bz2`
- `opinions-YYYY-MM-DD.csv.bz2` (by far the largest)

They are in CourtListener's public bucket `com-courtlistener-storage`, under `bulk-data/`. CourtListener's bulk-data page lists them and states the terms; read the terms before you download. With the AWS command line tool, no account is needed:

```sh
aws s3 ls --no-sign-request s3://com-courtlistener-storage/bulk-data/ | grep -E ' (citations|opinion-clusters|opinions)-[0-9]'
```

Pick the latest date that has all three files, then download each:

```sh
aws s3 cp --no-sign-request s3://com-courtlistener-storage/bulk-data/citations-YYYY-MM-DD.csv.bz2 .
aws s3 cp --no-sign-request s3://com-courtlistener-storage/bulk-data/opinion-clusters-YYYY-MM-DD.csv.bz2 .
aws s3 cp --no-sign-request s3://com-courtlistener-storage/bulk-data/opinions-YYYY-MM-DD.csv.bz2 .
```

## 2. Check each download

A cut-off download can look complete. Check each file before you build.

**Size and ETag.** Ask the bucket for each file's size and ETag:

```sh
aws s3api head-object --no-sign-request --bucket com-courtlistener-storage --key bulk-data/opinions-YYYY-MM-DD.csv.bz2
```

`ContentLength` must equal the file's size on your disk. Then compare the ETag with one computed from your copy. Save this as `etag.py`:

```python
import hashlib, math, os, sys

path, etag = sys.argv[1], sys.argv[2].strip('"')
size = os.path.getsize(path)
if "-" not in etag:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    print("OK" if h.hexdigest() == etag else "MISMATCH")
    sys.exit(0)
parts = int(etag.split("-")[1])
mib = 1 << 20
for part in (p * mib for p in range(1, 5121) if math.ceil(size / (p * mib)) == parts):
    digests = b""
    with open(path, "rb") as f:
        for _ in range(parts):
            digests += hashlib.md5(f.read(part)).digest()
    if hashlib.md5(digests).hexdigest() + "-" + str(parts) == etag:
        print("OK")
        sys.exit(0)
print("MISMATCH")
```

Run it with the file and the ETag that `head-object` printed:

```sh
python3 etag.py opinions-YYYY-MM-DD.csv.bz2 '"<ETag from head-object>"'
```

It must print `OK`. A file uploaded in parts has an ETag ending `-N`; the script tries each part size, in whole MiB, that gives N parts for the file's size. For a large file there are only one or two. It assumes the parts were a whole number of MiB, which is the usual case. If it prints `MISMATCH`, download the file again.

## 3. Build

Run the builder with the Python that veriph.ai is installed in (for an install in a virtual environment, that environment's `python`):

```sh
python -m beacon.store_build \
    --citations citations-YYYY-MM-DD.csv.bz2 \
    --clusters opinion-clusters-YYYY-MM-DD.csv.bz2 \
    --opinions opinions-YYYY-MM-DD.csv.bz2 \
    --out /path/on/a/large/disk/beacon.sqlite
```

- Without `--out`, the store goes in the user data folder (`$XDG_DATA_HOME/veriph-ai/courtlistener/beacon.sqlite`), where veriph.ai finds it with no setting. That folder is usually on the system disk, so most people should give `--out`. Through 1.2, a store already in the old `beacon` folder is still found.
- Each file's header is checked first, so a wrong or swapped file is refused in seconds.
- The store is built under `<out>.partial` and moved into place only when every step has finished and stored rows. If the build stops, delete the `.partial` file and run it again.
- When it finishes, it prints the counts of clusters, citation keys, contested keys and opinions, and the store's snapshot id. Keep that output.

## 4. Use it

Point veriph.ai at the store, unless you built it in the default place:

```sh
export BEACON_LOCAL_STORE=/path/on/a/large/disk/beacon.sqlite
veriph-ai doctor
```

Doctor's store line must read `local store: <path> (authoritative)`, and its citation existence line must read `reachable`. From then on, `veriph-ai check` and `veriph-ai intake` look citations up in the store. Lookups that need the network, such as the adverse-authority search without a local index, still follow `BEACON_NETWORK`.

If a run says the store is not identified, for example after copying it to another disk, run `veriph-ai store refresh`. It counts the store's rows and rewrites the small `beacon.snapshot.json` file beside it. It changes nothing in the store itself.
