"""Build everything from any company folder:

    python -m tradeready.pipeline --data /path/to/company-folder
"""
import argparse
import time

from . import config


def build(data=None, reset=True, verbose=True, ai=False):
    if data:
        config.set_data_dir(data)
    from . import classify, db, extract, ingest, profile, rules
    t = time.time()
    with db.connect() as con:
        db.init(con, reset=reset)
        ingest.ingest(con, verbose)
        classify.classify(con, verbose)
        profile.infer_self(con)
        extract.parties_from_tables(con)
        profile.learn_from_letterheads(con)
        profile.assign_authors(con)
        if verbose:
            print(profile.summary(con))
        extract.extract_all(con, verbose)
        if ai:
            from . import llm
            if llm.available():
                llm.ai_crawl(con, verbose=verbose)
            elif verbose:
                print("ai crawler skipped: no TR_LLM_BASE_URL / TR_LLM_API_KEY")
        db.apply_reviews(con)
        rules.run(con, verbose)
        from .auth import register_company
        name = profile.Profile(con).self_name or config.DATA_DIR.name
        register_company(config.DB_PATH.stem, config.DATA_DIR, name)
    if verbose:
        print(f"done in {time.time() - t:.1f}s  ->  {config.DB_PATH}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description="Ingest, classify, extract and flag a manufacturer's document folder")
    ap.add_argument("--data", help="company folder (default: first folder inside ./data)")
    ap.add_argument("--keep", action="store_true", help="do not drop existing tables first")
    ap.add_argument("--ai", action="store_true", help="also run the generative AI crawler (needs .env)")
    a = ap.parse_args()
    build(a.data, reset=not a.keep, ai=a.ai)
