# Usage

## Build and browse an inventory

```sh
python bucket_inventory.py --list-url 'https://your-authorized-endpoint.example/' --out ./private/inventory.jsonl
python build_index.py --inventory ./private/inventory.jsonl --out ./private/index
python bucket_fs.py --db ./private/index/inventory.sqlite3 --out ./private/downloads
```

The browser supports `ls`, `cd`, `pwd`, `tree`, `find`, `stat`, `du`, `largest`, `ext`, `get`, `cat`, `head`, `tail`, `wc`, `file`, `grep`, `sha256sum`, `strings`, `less`, `history`, `clear`, `help`, and `exit`. See [commands.md](commands.md) for arguments.

## Selective transfer

```sh
python selective_bucket_download.py --index ./private/index/inventory.sqlite3 --path 'reports/'
python selective_bucket_download.py --index ./private/index/inventory.sqlite3 --path 'reports/' --download --base-url 'https://assets.example/'
```

The first invocation previews selected objects and byte totals. Transfer requires `--download`. `--verify` checks existing local data without network access.

## Manager

```sh
python manager.py project create case_alpha
python manager.py cdn add case_alpha endpoint_a --base-url 'https://assets.example.invalid/' --list-url 'https://listing.example.invalid/'
python manager.py status case_alpha endpoint_a
python manager.py run case_alpha endpoint_a bucket_inventory -- --help
```

Manager script arguments after `--` are forwarded to the selected program.
