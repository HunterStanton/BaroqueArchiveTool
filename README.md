# BaroqueArchiveTool

Extractor for `DATA.DIR` / `DATA.BIN` archives from the PS2 game Baroque, as the name implies.

The tool currently extracts the archive contents only. Rebuilding of `DATA.DIR` / `DATA.BIN` is not supported yet, but is intended to be in the future.

## Usage

From a directory containing `DATA.DIR`, `DATA.BIN`, and `extract_data.py`:

```powershell
python .\extract_data.py .\extracted
```

Using explicit paths to the archive files:

```powershell
python .\extract_data.py .\extracted --dir "C:\path\to\DATA.DIR" --bin "C:\path\to\DATA.BIN"
```

Validate the archive without writing files:

```powershell
python .\extract_data.py .\extracted --dry-run
```

## Options / Switches

- `--dir`: Path to `DATA.DIR`. Default uses the `DATA.DIR` in the current directory.
- `--bin`: Path to `DATA.BIN`. Default uses the `DATA.BIN` in the current directory.
- `--include-chunks`: Also dumps out the large outer archive chunks under `_chunks/`.
- `--overwrite`: Replaces any files that already exist in the output directory.
- `--dry-run`: Parses and validates the archive ranges without writing any files. Useful if you want to try rebuilding or editing an archive yourself.
- `--verbose`: Prints the extraction progress.
