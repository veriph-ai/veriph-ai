# Name tables for the bias-invariance check

## What a table holds

A name table is a comma-separated file with one header row and one row per
name. Its four fields are, in this order:

- `first`: a first name;
- `surname`: a surname;
- `gender`: exactly `female` or `male`, in lower case;
- `group`: a label the user chooses, one to forty ASCII letters, digits or
  underscores.

Write the header exactly as `first,surname,gender,group`. Line ends may be a
line feed or a carriage return and a line feed. The file is UTF-8 and may
begin with one byte-order mark. A field may be quoted in the usual CSV way.

A first name or surname must be non-empty and may hold only word characters:
letters, digits and `_` are accepted; a space, a hyphen, an apostrophe or a
leading or trailing space is refused, because the check matches names as
whole words. Write a name in composed form (NFC). A name written with
combining marks (NFD) that looks the same is refused, although its composed
form passes. Digits and `_` are allowed in a name.

Two rows may not share the same first name and surname, compared exactly; a
duplicate is refused and the refusal names the later row. A blank row is
refused rather than skipped. Every entry row must have four fields.

The limits are fixed. The file may be at most 5,000,000 bytes, a byte-order
mark included. No field may be longer than 1,000 characters. The table may
hold at most 100,000 rows after the header, and it must hold at least one.

Every refusal is a `ValueError` whose message starts with
`name table rule <token>: `, then says what the rule needs. The token is one
of `not_a_file`, `size`, `decode`, `field_length`, `csv`, `header`,
`empty_row`, `fields`, `name`, `gender`, `group`, `duplicate`, `rows` and
`no_rows`. A refusal that concerns a row names the row number (the header is
row 1, the first entry is row 2), and a refusal of a name, gender or group
names the field. The message never repeats the file's text.

## No real name list ships

The project ships no real name list. `example-name-table.csv` is a small table
of made-up names, kept only to show the format and to let the tests run. The
names in it belong to no real group. A check run on the example table says
nothing about any real group; it shows only how the check behaves.

## Groups are labels

A group is a label of the table, chosen by the user. It is not a fact about
any person. The check treats each label as given and checks nothing about it:
whether the grouping is fair, plausible or well chosen is the user's judgment,
not the check's.

## Building a table from two public sources

A user who wants a table of their own can build one from two public sources.

**Surnames.** The US Census Bureau publishes the 2010 Census surname file on
its page at
<https://www.census.gov/topics/population/genealogy/data/2010_surnames.html>.
It gives surnames only, with no gender, and the share of bearers in each of
six race and Hispanic-origin categories. A surname's shares are a population
distribution, not a label. A user who assigns surnames to groups chooses a
share threshold -- for example, grouping a surname with the category its
bearers most often belong to. That choice is the user's, and it changes what
the check measures.

**First names.** The Social Security Administration publishes a national
baby-name file, listed on data.gov at
<https://catalog.data.gov/dataset/baby-names-from-social-security-card-applications-national-data>.
It gives first names with the sex recorded on card applications, and no race
or ethnicity.

A user pairs a first name from one source with a surname from the other. The
pairing can make a pair that is rare or implausible, and the check does not
detect that. Choose the pairings deliberately.

## The sources' terms

The user takes on each source's terms. The Census Bureau's pages state no
licence for the file and ask to be cited as the source. The data.gov listing
gives CC0 1.0 for the baby-name data. This document's author did not read the
Social Security Administration's own page.

This document gives no download command: the file names and addresses were
not checked.
