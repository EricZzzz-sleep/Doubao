"""Build everything from the folder: python -m avon.pipeline"""
import argparse
import time

from . import classify, db, extract, ingest, rules


def build(reset=True, verbose=True):
    t = time.time()
    with db.connect() as con:
        db.init(con, reset=reset)
        ingest.ingest(con, verbose)
        classify.classify(con, verbose)
        extract.extract_all(con, verbose)
        db.apply_reviews(con)
        rules.run(con, verbose)
    if verbose:
        print(f"done in {time.time() - t:.1f}s")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Ingest, classify, extract and flag the Avonbrook data room")
    ap.add_argument("--keep", action="store_true", help="do not drop existing tables first")
    build(reset=not ap.parse_args().keep)
