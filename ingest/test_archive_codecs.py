"""Exercise production archive writers without contacting GCS."""

import io
from unittest.mock import Mock

import pandas as pd
import pyarrow.parquet as pq

from pipeline import read_state, write_state
from store import write_gcs


def test_zstd_archives_and_legacy_reads() -> None:
    bucket = Mock()
    blob = bucket.blob.return_value
    frame = pd.DataFrame({"period": ["2026-09-30"] * 2, "shares": [10.5, None]})
    blob.download_as_bytes.return_value = frame.to_parquet(index=False, compression="snappy")
    pd.testing.assert_frame_equal(read_state(bucket, "state"), frame)
    write_state(bucket, "state", "raw/", frame, {})
    write_gcs(bucket, {}, {"holdings": frame})
    assert blob.upload_from_string.call_count == 2
    for call in blob.upload_from_string.call_args_list:
        data = call.args[0]
        group = pq.read_metadata(io.BytesIO(data)).row_group(0)
        assert all(group.column(i).compression == "ZSTD" for i in range(group.num_columns))
        blob.download_as_bytes.return_value = data
        pd.testing.assert_frame_equal(read_state(bucket, "state"), frame)
