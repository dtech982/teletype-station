import logging

# The station logs warnings (relay unreachable, stops) to its log file. Tests
# trigger them on purpose; keep them out of the test output.
logging.getLogger("ttystation").addHandler(logging.NullHandler())
logging.getLogger("ttystation").propagate = False
