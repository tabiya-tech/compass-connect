from textwrap import dedent

from app.agent.prompt_template.format_prompt import replace_placeholders_with_indent


class TestReplacePlaceholdersWithIndent:
    def test_replaces_single_and_multiple_placeholders_on_same_line(self):
        template = "Hello {first} {last}!"
        result = replace_placeholders_with_indent(template, first="Jane", last="Doe")
        assert result == "Hello Jane Doe!"

    def test_preserves_indentation_for_multiline_replacements(self):
        template = dedent("""\
            <Input>
                Items: {items}
            </Input>
        """)
        result = replace_placeholders_with_indent(template, items="first\nsecond\nthird")
        assert result == dedent("""\
            <Input>
                Items: first
                       second
                       third
            </Input>""")

    def test_omits_template_comment_lines_but_preserves_slashes_in_values(self):
        template = dedent("""\
            /// template comment
            Line: {value}
        """)
        result = replace_placeholders_with_indent(template, value="first\n/// literal user line")
        assert result == "Line: first\n      /// literal user line"

    def test_does_not_rescan_inserted_values_for_placeholders(self):
        template = "Location: '{location}'\nCompany: '{company}'"
        result = replace_placeholders_with_indent(
            template,
            location="{location} near {company}",
            company="Acme {location}",
        )
        assert result == "Location: '{location} near {company}'\nCompany: 'Acme {location}'"

    def test_keeps_unknown_placeholders_and_replaces_known_ones_on_same_line(self):
        template = "Keep {unknown} and replace {known}"
        result = replace_placeholders_with_indent(template, known="value")
        assert result == "Keep {unknown} and replace value"

    def test_handles_empty_and_none_replacements(self):
        template = "A='{a}' B='{b}'"
        result = replace_placeholders_with_indent(template, a="", b=None)
        assert result == "A='' B=''"
