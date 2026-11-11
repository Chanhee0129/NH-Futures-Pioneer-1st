"""설정의 웹소켓 허용 지연이 StreamOpportunity에 반영되는지 검증한다."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from opportunity.streaming import StreamOpportunity
from tests.helpers import config


class StreamDelayConfigTest(unittest.TestCase):
    def test_default_keeps_two_seconds(self):
        stream = StreamOpportunity(config(), lambda event: None)
        self.assertEqual(stream.max_delay_seconds, 2.0)

    def test_config_value_is_used(self):
        stream = StreamOpportunity(config(max_stream_delay_seconds=5.0), lambda event: None)
        self.assertEqual(stream.max_delay_seconds, 5.0)

    def test_explicit_argument_overrides_config(self):
        stream = StreamOpportunity(config(max_stream_delay_seconds=5.0), lambda event: None,
                                   max_delay_seconds=3.0)
        self.assertEqual(stream.max_delay_seconds, 3.0)

    def test_out_of_range_rejected(self):
        for value in (0, -1, 10.5, float("nan")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                config(max_stream_delay_seconds=value)


if __name__ == "__main__":
    unittest.main()
