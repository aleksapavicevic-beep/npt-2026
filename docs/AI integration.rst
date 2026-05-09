AI integration
**************

Overview
========

CMS includes optional AI-assisted tools intended to help administrators prepare
and review programming contest tasks. These tools are not required for running a
contest, and CMS continues to work normally when no AI provider is configured.

The current AI integration focuses on three administrative workflows:

* generating a new task from a natural-language description;

* generating additional test cases for an existing task;

* applying optional AI-based requirement checks during grading.

AI-generated content should be treated as a draft. Administrators should review
generated statements, generators, reference solutions, test cases, and grading
rules before using them in a real contest.


Configuration
=============

AI support is configured through the CMS configuration file and, depending on
the provider, environment variables. A deployment can use a configured endpoint
or one of the supported provider API keys.

The relevant options live in the ``[ai]`` section of :file:`cms.toml`.
The common fields are:

``enabled``
  Enables AI support explicitly. CMS may still detect an AI provider if an
  endpoint or supported API key is configured.

``provider``
  Selects a built-in provider. Supported values are ``openai`` and
  ``huggingface``.

``endpoint``
  Uses a custom HTTP endpoint instead of a built-in provider.

``api_key``
  Provides a provider key in :file:`cms.toml`. For OpenAI, this can also be
  supplied through ``OPENAI_API_KEY``. For HuggingFace, set
  ``HUGGINGFACE_API_KEY`` in the environment.

``model``
  Selects the model requested from the provider.

``timeout``
  Controls how long CMS waits for a provider response, in seconds.

If ``endpoint`` is set, CMS treats it as a custom provider and sends requests to
that URL. Otherwise, CMS uses the configured built-in provider or detects one
from the available API keys.

For example, an OpenAI-backed setup can be configured as follows:

.. sourcecode:: toml

    [ai]
    enabled = true
    provider = "openai"
    model = "gpt-3.5-turbo"
    timeout = 60.0

with the key provided by the environment:

.. sourcecode:: bash

    export OPENAI_API_KEY="sk-..."

A HuggingFace-backed setup is similar:

.. sourcecode:: toml

    [ai]
    enabled = true
    provider = "huggingface"
    model = "openai/gpt-oss-20b:fastest"
    timeout = 60.0

with:

.. sourcecode:: bash

    export HUGGINGFACE_API_KEY="hf_..."

When using a custom endpoint, configure the endpoint URL directly:

.. sourcecode:: toml

    [ai]
    enabled = true
    endpoint = "https://example.com/cms-ai"
    api_key = "..."
    timeout = 60.0

Do not commit real provider keys to the repository. In production, prefer
environment variables or another secret-management mechanism controlled by the
deployment.


Task generation
===============

The task generator lets an administrator describe a programming problem in
plain text and receive a ready-to-use task. CMS first asks the AI provider to
produce a reference solution and then uses that solution as additional context
to generate a matching input generator. Before anything is saved to the
database, CMS checks that the two programs work together and lets the
administrator preview the generated examples.

The feature is accessible from the Admin Web Server under
:guilabel:`Tasks → Generate task from description`.

Filling in the form
-------------------

The generation form collects the following fields:

``Task internal name``
  A unique, lowercase identifier used throughout CMS (for example
  ``odd_number``). Only lowercase letters, digits, and underscores are
  accepted. This field is required.

``Task title``
  A human-readable display name shown in the contest interface. If left empty,
  CMS uses the internal name as the title.

``Programming language``
  The language in which participants are expected to submit. The generator and
  reference solution are produced in the same language. Supported values are
  ``C``, ``C++``, ``Python``, and ``Java``.

``Problem description``
  A free-text description of the problem. The more precise the description, the
  better the generated code. Include the input format, output format,
  constraints, and any special rules. The description is also converted to a
  PDF and stored as the task statement.

After filling in the fields, click :guilabel:`Generate input generator and
solution` to start the generation.

Generation
----------

CMS sends the problem description to the configured AI provider in two steps.
First it generates a reference solution; then it generates an input generator,
using the solution as additional context so the two are compatible.

After generation, CMS immediately runs the generator against the solution with
a single test case. If that run fails and the error appears to come from the
generator, CMS asks the AI provider to repair the generator automatically. This
repair loop runs at most twice. A repaired generator that produces the same
source as the previous attempt, or an empty response, stops the loop early.

When generation is complete, the page shows the input generator and the
reference solution in syntax-highlighted editors. Both can be edited by hand
before the task is saved. If the AI response cannot be turned into a usable
task yet, CMS still shows the raw response so the administrator can inspect
what the provider returned.

Preview
-------

To check the generated code before creating a task, set :guilabel:`Number of
examples` (between 1 and 10; default 3) and click :guilabel:`Play`. CMS runs
the generator with different random seeds and passes each result through the
solution, then displays a table of input/output pairs.

If the generator or solution fails during preview, the page shows the execution
error below the editors instead of a table. The code can be corrected in the
editor and the preview re-run as many times as needed without creating any
database records.

Creating the task
-----------------

Once the preview looks correct, click :guilabel:`Create task`. CMS performs
the following steps:

* checks that a task with the given internal name does not already exist;

* creates a ``Task`` record and a ``Dataset`` named *Generated dataset*, with
  the ``Batch`` task type, ``Sum`` scoring (100 points total), and autojudging
  enabled;

* sets the submission format to match the generated task name;

* converts the problem description to a PDF and stores it as the task
  statement;

* stores the input generator and the reference solution as task attachments
  (``input_generator.pdf`` and ``solution.pdf``);

* stores the previewed input/output pairs as test cases in the dataset.

If no preview has been run yet, CMS generates the test cases automatically
before saving. If that run fails entirely, the page shows an error and no task
is created. If only some test cases can be saved, CMS creates the task and
shows a notification with the count of saved test cases.

After a successful save, CMS redirects to the task detail page where the
submission format, scoring parameters, time and memory limits, and all other
task settings can be adjusted.


Test case generation
====================

For an existing task, CMS can generate additional test cases from the task
statement. On the task page, each dataset has a :guilabel:`Generate AI tests`
action in the :guilabel:`Test cases` section. The action is shown only to
administrators with full permissions.

CMS reads the statement, asks the AI provider to generate a reference solution
and an input generator, previews several examples, and stores the resulting
input/output pairs as new private test cases in the selected dataset.

If the generator or the solution fails completely, no test case is stored and
CMS shows a notification with the error. If some preview rows are produced,
those rows are saved even when the full generation run is not perfect.

After adding AI-generated test cases, an administrator should still review the
new inputs and outputs before relying on them in a real contest.


AI grading
==========

AI grading adds optional requirement checks after the regular CMS scoring step.
It is not a score type; instead, it applies a multiplier to the score that the
task would normally produce. It is intended for task-specific structural
requirements, such as requiring a particular approach, technique, or data
structure.

Configuration lives in the dedicated :guilabel:`AI Grading` section on the
task page. CMS stores the settings in a hidden task attachment named
``cms_ai_grading_rules.json``. The section lets administrators edit the rules
manually or generate them from the current statement.

Each rule has:

* a name;
* a requirement description;
* a penalty multiplier between ``0`` and ``1``;
* an optional list of programming languages; if the submission's language is not
  in the list, CMS skips that rule for that submission and it does not affect
  the final multiplier.

The ``Problem context`` field provides extra information that is included in
the evaluation prompt together with the rules. The ``Combine penalties``
setting controls how multiple failing rules affect the final multiplier:

* ``product`` multiplies the multipliers of all failed rules;
* ``minimum`` uses the smallest multiplier among the failed rules.

If no rule fails, the final multiplier is ``1`` and the score is unchanged.

When a submission is scored, CMS evaluates each applicable rule in two stages.
First it attempts a local check using static analysis: for Python submissions
CMS inspects the abstract syntax tree for direct recursive calls, and for other
languages it applies pattern matching to the source text. If the local check
produces a confident result, no AI provider is contacted. If the local check is
inconclusive and an AI provider is configured, CMS sends the source code
together with the rule descriptions and the problem context to the provider and
requests a structured evaluation.

The AI grading summary displays one row per evaluated rule. Each row shows
whether the submission complied with the rule, the confidence of that
determination on a scale from ``0`` to ``1``, a short explanation, and any
evidence extracted from the source. Below the per-rule table, the summary shows
the overall multiplier that was applied to the base score.

The :guilabel:`Generate from statement` button asks CMS to infer explicit
algorithmic requirements from the statement and fills the form with the
result. Nothing is saved until :guilabel:`Update` is clicked.

The :guilabel:`Hide AI summary from contestants` option controls whether the
submission-details page shows the AI Requirement Check table to contestants.
When the option is enabled, contestants do not see the AI grading summary, but
the stored score adjustment still applies.

If the stored configuration cannot be loaded, CMS shows the error on the task
page so that administrators can fix or replace the attachment.


Operational notes
=================

AI features depend on external services and should be used carefully in contest
operations.

When an AI provider is unavailable or returns a timeout during submission
scoring, CMS falls back to the local heuristic checks only. Rules that cannot
be evaluated heuristically are left inconclusive and do not affect the score.
The base score computed by the regular scoring step is always preserved
regardless of provider failures.

Task and test case generation require a working provider connection. If the
provider rejects the request or returns a response CMS cannot parse, no
database records are created and CMS shows the raw response or an error
notification.

Sending task statements and contestant source code to an external provider
raises privacy considerations. Administrators should verify that the chosen
provider's data-handling terms are acceptable for the contest before enabling
AI features.

Generated statements, generators, reference solutions, test cases, and grading
rules should always be reviewed by a human before a contest uses them.
