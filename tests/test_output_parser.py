from jupyter_mcp.models import DisplayOutput, ErrorOutput, StreamOutput
from jupyter_mcp.output_parser import parse_output, parse_outputs


def test_normalizes_stream_lines_and_traceback() -> None:
    outputs = parse_outputs(
        [
            {"output_type": "stream", "name": "stdout", "text": ["one", "\ntwo\n"]},
            {
                "output_type": "error",
                "ename": "ValueError",
                "evalue": "bad value",
                "traceback": ["line one", "line two"],
            },
        ]
    )

    assert outputs[0] == StreamOutput(output_type="stream", name="stdout", text="one\ntwo\n")
    assert outputs[1] == ErrorOutput(
        output_type="error",
        ename="ValueError",
        evalue="bad value",
        traceback="line one\nline two",
    )


def test_preserves_rich_mime_data() -> None:
    raw = {
        "output_type": "display_data",
        "data": {
            "text/html": "<strong>result</strong>",
            "image/png": "iVBORw0KGgo=",
            "application/json": {"value": 42},
        },
        "metadata": {"image/png": {"width": 640}},
    }

    parsed = parse_output(raw)

    assert isinstance(parsed, DisplayOutput)
    assert parsed.data == raw["data"]
    assert parsed.metadata == raw["metadata"]
