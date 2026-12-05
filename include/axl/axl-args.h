/* SPDX-License-Identifier: Apache-2.0 */
/* Copyright 2026 AximCode */

/** @file axl-args.h
 *
 * Declarative command-line parser for AXL tools. A tool declares a
 * static AxlArgsNode tree (program name + flags + positionals +
 * handler, OR a list of child verbs) and calls axl_args_run from
 * main. The framework parses argv, validates types and bounds,
 * generates a structured `--help`, and dispatches to the matching
 * leaf handler.
 *
 * The same `AxlArgsNode` type describes the root program AND every
 * verb at every level. A node is either a **leaf** (sets `handler`,
 * optionally `positionals`) or a **branch** (sets `verbs`, an array
 * of child nodes terminated by a zero entry). Mutually exclusive,
 * validated at parse time.
 *
 * **Single-leaf tool** (one shape, no verbs):
 *
 * @code
 * static int do_run(AxlArgs *a) {
 *     const char *path = axl_args_get_string(a, "path");
 *     return process(path);
 * }
 *
 * static const AxlArgDesc positionals[] = {
 *     { .name = "path", .type = AXL_ARG_STRING, .required = true,
 *       .help = "Input file" },
 *     {0}
 * };
 *
 * int main(int argc, char **argv) {
 *     return axl_args_run(argc, argv, &(AxlArgsNode){
 *         .name = "mytool", .help = "Process a file",
 *         .positionals = positionals, .handler = do_run,
 *     });
 * }
 * @endcode
 *
 * **Multi-verb tool** (one level of verbs):
 *
 * @code
 * static const AxlArgsNode verbs[] = {
 *     { .name = "show", .handler = do_show, .positionals = slot_arg,
 *       .help = "Decoded fields for one slot" },
 *     { .name = "list", .handler = do_list,
 *       .help = "List populated slots" },
 *     {0}
 * };
 *
 * int main(int argc, char **argv) {
 *     return axl_args_run(argc, argv, &(AxlArgsNode){
 *         .name = "memspd", .help = "Read JEDEC SPD content",
 *         .flags = flags, .verbs = verbs,
 *     });
 * }
 * @endcode
 *
 * **Nested verbs** (`mytool <category> <verb>` shape):
 *
 * @code
 * static const AxlArgsNode bios_verbs[] = {
 *     { .name = "test", .handler = bios_test, .help = "..." },
 *     { .name = "pci",  .handler = bios_pci,  .help = "..." },
 *     {0}
 * };
 *
 * static const AxlArgsNode top_verbs[] = {
 *     { .name = "bios", .verbs = bios_verbs,
 *       .help = "BIOS / SMBIOS subcommands" },
 *     { .name = "load", .handler = do_load, .positionals = load_args,
 *       .help = "Load and run a UEFI image" },
 *     {0}
 * };
 *
 * int main(int argc, char **argv) {
 *     return axl_args_run(argc, argv, &(AxlArgsNode){
 *         .name = "mytool", .help = "Hardware diagnostic CLI",
 *         .verbs = top_verbs,
 *     });
 * }
 * @endcode
 *
 * **Branch with a default handler** — the `mytool bios` → "print
 * summary" pattern. Same node sets BOTH `verbs` and `handler`;
 * the handler runs only when no sub-verb is supplied.
 *
 * @code
 * static const AxlArgsNode bios_verbs[] = {
 *     { .name = "info", .handler = bios_info, .help = "Type 0 summary" },
 *     { .name = "test", .handler = bios_test, .help = "Walk every record" },
 *     {0}
 * };
 *
 * static const AxlArgsNode bios_node = {
 *     .name    = "bios",
 *     .help    = "BIOS / SMBIOS subcommands",
 *     .verbs   = bios_verbs,
 *     .handler = bios_info,    // fires when 'mytool bios' has no sub-verb
 * };
 * @endcode
 *
 * `--help`, `-h`, and a lone `?` are always recognised and recurse
 * naturally — `mytool --help` shows the top tree, `mytool bios ?` shows
 * just the bios subtree. `?` is a help alias for legacy-tool parity: any
 * node that accepts a flag treats a bare `?` as `--help` for that node
 * (after `--` it is an ordinary positional). Unknown flags / verbs /
 * out-of-range typed args produce an error message qualified by the full
 * breadcrumb (`mytool bios: unknown verb 'flarble'`) and the auto-generated
 * usage, exit non-zero, no handler invocation.
 *
 * **Universal `-b` / `--page`.** The UEFI shell's page-break convention is
 * recognised for every tool (so it is never an "unknown flag") and wired to
 * the shell's own screen-at-a-time paging via
 * @ref axl_console_set_page_break for the duration of the run — no per-tool
 * code. Each spelling defers independently to a tool that declares that
 * exact flag: a tool's own short `-b` keeps `-b`, a tool's own `page` flag
 * keeps `--page` (walking parents), and an unrelated same-named flag never
 * revokes the other spelling. Consumed like `--help` before flag parsing;
 * an ordinary positional after `--`.
 *
 * **Help format.** The generated help is terse: a `Usage:` line, then one
 * aligned list of positionals, flags, and a single `-h, --help` row — no
 * `Arguments:` / `Flags:` section headers and no `(optional)` suffix (the
 * `[<name>]` brackets in the Usage line already mark optional positionals).
 * The left column auto-sizes to the longest entry so it reads like a
 * hand-written usage block.
 *
 * **Negative-number positionals.** A token of the form `-<digit>` or
 * `-.<digit>` (e.g. `-1`, `-.5`) is treated as a positional, not a
 * flag — numeric short-flags can't be registered, so there's no
 * ambiguity. This lets handlers receive negative numeric operands
 * directly (`mytool add .10 -1`).
 *
 * **`--` end-of-options.** A bare `--` token ends option parsing for
 * the *current* node: it is consumed, and every following token is a
 * positional unconditionally (flags, `-h`, `?`, and the bare `help` word
 * are no longer special). At a branch the next token still selects a
 * verb; the chosen sub-command then parses its own argv slice fresh,
 * so `--` does not propagate across levels (matches git/cargo
 * scoping). Use it for positionals that start with `-`
 * (`mytool trust -- -dashfile.efi`).
 *
 * **Flag and `user_data` visibility across levels.** Flags declared
 * on a parent node are visible to descendant handlers via the same
 * accessors (`axl_args_get_*` walks up the parent chain on miss).
 * `user_data` works the same way — descendants inherit the nearest
 * non-NULL parent value. Per-leaf positionals are leaf-local.
 */

#ifndef AXL_ARGS_H
#define AXL_ARGS_H

#include <axl/axl-macros.h>   /* AXL_CB_NOEXCEPT on callback declarations */

#include <stddef.h>
#include <stdint.h>
#include <stdbool.h>

#ifdef __cplusplus
extern "C" {
#endif

// ---------------------------------------------------------------------------
// Argument descriptors
// ---------------------------------------------------------------------------

/**
 * @brief Argument value type. Drives parsing and validation.
 */
typedef enum {
    AXL_ARG_BOOL,    ///< Presence flag (no value); --flag / -f
    AXL_ARG_STRING,  ///< String value
    AXL_ARG_U8,      ///< uint8_t with optional [min,max] bounds
    AXL_ARG_U16,     ///< uint16_t
    AXL_ARG_U32,     ///< uint32_t
    AXL_ARG_U64,     ///< uint64_t
    AXL_ARG_S64,     ///< int64_t (only signed type supported)
    AXL_ARG_MULTI,   ///< Repeatable string (variadic positional, or repeatable flag)
    AXL_ARG_CHOICE,  ///< String value restricted to a caller-supplied set
} AxlArgType;

/**
 * @brief Single-argument descriptor — used for both flags and
 *     positional arguments.
 *
 * Designated initializers expected: only the fields you care about
 * need to be set (zero defaults are sane for all fields).
 *
 * For numeric types (`AXL_ARG_U8`..`AXL_ARG_S64`):
 *  - @c base: 0 (auto-detect 0x prefix), 10, or 16 — passed to the
 *    axl_str_to_u64 family. Default 0 = auto.
 *  - @c min, @c max: inclusive bounds. Each independently 0 = no
 *    bound (so a U8 with `.min = 0, .max = 0xFF` is the same as
 *    "no bounds at all").
 *  - For `AXL_ARG_S64` the bounds are cast as `int64_t`. To express
 *    a negative lower bound, set `.min = (uint64_t)(int64_t)-N` —
 *    two's complement round-trips through the cast.
 *
 * For positionals: @c short_name and @c default_value are ignored.
 * Position in the array determines argument order. The LAST entry
 * may have @c type == @c AXL_ARG_MULTI to mean "collect all
 * remaining positionals" (variadic tail).
 */
typedef struct {
    const char  *name;          ///< long name; positional arg name; lookup key
    char         short_name;    ///< short flag (single char), 0 if none
    AxlArgType   type;
    const char  *default_value; ///< default for flags when unset, NULL = unset
    const char  *help;          ///< one-line description (shown in --help)
    bool         required;      ///< (positionals only) error if missing
    /// Omit this flag/positional from `--help` output entirely (it is still
    /// parsed and accepted normally). For internal test/diagnostic knobs that
    /// would clutter a user-facing usage block — e.g. a tool's headless-test
    /// seams. Hidden entries do not affect the help column width either.
    bool         hidden;
    int          base;          ///< (numeric types) 0 (auto) | 10 | 16
    uint64_t     min;           ///< (numeric types) inclusive min, 0 = none
    uint64_t     max;           ///< (numeric types) inclusive max, 0 = none
    /// (`AXL_ARG_CHOICE` only) NULL-terminated array of allowed string
    /// values; the framework rejects any input not present here with
    /// the same breadcrumb-prefixed error it uses for out-of-range
    /// numerics, and lists the choices in `--help`. Comparison is
    /// case-sensitive by default; set choices_case_insensitive
    /// to relax. NULL or empty array makes a CHOICE behave like an
    /// unconstrained AXL_ARG_STRING.
    const char *const *choices;
    /// (`AXL_ARG_CHOICE` only) when true, match against choices
    /// using ASCII case-folded comparison (`axl_strcasecmp`). Folds
    /// letters only — non-ASCII bytes compare as bytes, so localized
    /// or UTF-8 multi-byte choice strings still effectively match
    /// case-sensitively. The returned string reflects the user's
    /// original casing; only the validation step is case-insensitive.
    /// Default false preserves the byte-equal contract earlier
    /// consumers rely on.
    bool               choices_case_insensitive;
} AxlArgDesc;

// ---------------------------------------------------------------------------
// Parse status
// ---------------------------------------------------------------------------

/**
 * @brief Why axl_args_run() refused a command line: a stable code for each
 *     failure kind the parser reports.
 *
 * Read it from axl_args_run_status()'s out-parameter, or after
 * axl_args_run() with axl_args_last_status(). The printed messages are for
 * people and may be reworded; these codes are for programs (a test
 * asserting WHICH error a command line produced, a caller choosing its own
 * wording). Numeric values are part of the contract: they never change,
 * and a new kind only ever extends the negative range.
 *
 * Each code is listed with the first line the parser prints for it. In
 * those lines `PATH` is the breadcrumb of the level that failed (`mytool`,
 * `mytool bios`), an upper-case word is a value filled in, and everything
 * else is literal -- the angle brackets of `<NAME>` included. A value check
 * names a positional with `--` too, as it does a flag: a bad positional
 * `count` reads `PATH: 'VALUE' for --count ...`. Unless the entry says
 * otherwise, the line is followed by a blank line and the failing level's
 * help.
 *
 * A numeric @c default_value that does not parse or is out of range prints
 * its message (with `default` as the `PATH`) on every run but refuses
 * nothing: the run's status is not affected.
 */
typedef enum {
    /// The command line parsed: a handler ran (whatever it returned), or
    /// `--help` / `-h` / `?` / a branch's bare `help` printed help.
    AXL_ARGS_OK               =   0,
    /// A flag no level declares (a parent's flags count). Long, short, or
    /// a letter inside a short bundle:
    /// `PATH: unknown flag --NAME` or `PATH: unknown flag -C`.
    AXL_ARGS_UNKNOWN_FLAG     =  -1,
    /// A value-taking flag was the last token, with no value attached:
    /// `PATH: --NAME requires a value` or `PATH: -C requires a value`.
    AXL_ARGS_MISSING_VALUE    =  -2,
    /// A numeric flag or positional whose value does not parse as an
    /// integer in its declared base -- including one that overflows
    /// `AXL_ARG_U64` / `AXL_ARG_S64`, and a negative value for an unsigned
    /// type: `PATH: 'VALUE' for --NAME is not a valid integer`.
    AXL_ARGS_NOT_AN_INTEGER   =  -3,
    /// An `AXL_ARG_U8` / `U16` / `U32` value too large for its type:
    /// `PATH: 'VALUE' for --NAME exceeds the type's range`.
    AXL_ARGS_TYPE_RANGE       =  -4,
    /// A numeric value under the descriptor's @c min:
    /// `PATH: 'VALUE' for --NAME is below min MIN`.
    AXL_ARGS_BELOW_MIN        =  -5,
    /// A numeric value over the descriptor's @c max:
    /// `PATH: 'VALUE' for --NAME exceeds max MAX`.
    AXL_ARGS_ABOVE_MAX        =  -6,
    /// An `AXL_ARG_CHOICE` value not in its @c choices:
    /// `PATH: 'VALUE' for --NAME is not one of: CHOICES` (comma-separated).
    AXL_ARGS_NOT_A_CHOICE     =  -7,
    /// A positional past the last one a leaf declares, when the leaf
    /// declares positionals and has no `AXL_ARG_MULTI` tail (a leaf that
    /// declares none accepts any number):
    /// `PATH: unexpected argument 'VALUE'`.
    AXL_ARGS_UNEXPECTED_ARG   =  -8,
    /// A @c required positional was not given:
    /// `PATH: missing required argument <NAME>`.
    AXL_ARGS_MISSING_ARG      =  -9,
    /// A branch's first non-flag token names none of its verbs:
    /// `PATH: unknown verb 'WORD'`.
    AXL_ARGS_UNKNOWN_VERB     = -10,
    /// A branch with no default handler was given no verb. Prints no
    /// message line: only the branch's help.
    AXL_ARGS_MISSING_VERB     = -11,
    /// The node tree itself is wrong -- a program bug, not a user error.
    /// Refused before parsing that level, with no help:
    /// `PATH: misconfigured (no verbs and no handler)` or
    /// `PATH: misconfigured (branch nodes cannot have positionals)`, and
    /// silently for a NULL node or node name. Refused mid-parse, with no
    /// message line but with help: a value given to a descriptor whose
    /// @c type is not an #AxlArgType (such a flag given no value at all
    /// reports #AXL_ARGS_MISSING_VALUE first, as any value-taking flag
    /// does).
    AXL_ARGS_MISCONFIGURED    = -12,
    /// The breadcrumb of nested verb names exceeds the parser's 255-byte
    /// buffer: `args: command path too long`. No help follows.
    AXL_ARGS_PATH_TOO_LONG    = -13,
    /// The parser could not allocate its own state. Prints no message
    /// line (help follows only when the failure came mid-parse).
    AXL_ARGS_NO_MEMORY        = -14,
} AxlArgsStatus;

// ---------------------------------------------------------------------------
// Node tree
// ---------------------------------------------------------------------------

typedef struct AxlArgs AxlArgs;
typedef struct AxlArgsNode AxlArgsNode;

/**
 * @brief Verb handler signature. Return value becomes the program's
 *     exit code.
 *
 * The @p args object exposes parsed flags and positional values via
 * the @c axl_args_get_* accessors; flags declared on parent nodes
 * are visible (the accessors walk up the parent chain on miss).
 *
 * **Lifetime contract** — important when the handler enters an event
 * loop (axl_loop_run) or otherwise blocks before returning:
 *  - The @c AxlArgs struct itself, all `axl_args_get_*` accessor
 *    return values, and the variadic-positional view all live until
 *    the handler returns to axl_args_run (every level's
 *    `AxlArgs` lives on its own stack frame, so a deep handler still
 *    sees its parent's flags through the recursion).
 *  - String values returned by @c axl_args_get_string and
 *    @c axl_args_get_multi point into the program's @c argv (which
 *    the runtime keeps alive for the program's lifetime). They
 *    remain valid even after the handler returns — safe to stash in
 *    a global and reference from a later AxlLoop callback.
 *  - Iteration views (@c axl_args_get_pos_count, @c get_multi_count,
 *    and the underlying arrays) are freed when the handler returns.
 *    Loop callbacks that need to inspect repeatable flags or
 *    variadic positionals must capture them inside the handler
 *    before entering the loop.
 *  - Numeric values are plain values — copy and use freely.
 *
 * In short: extract everything you need from @p args **before**
 * entering @c axl_loop_run; never call @c axl_args_get_* from a
 * loop callback.
 */
typedef int (*AxlVerbHandler)(AxlArgs *args) AXL_CB_NOEXCEPT;

/**
 * @brief Optional pre-handler hook. Called once at this node's level
 *     after argument parsing succeeds, before recursing into a child
 *     verb (branch) or invoking the leaf handler. Useful for setting
 *     up shared resources whose lifetime spans every descendant
 *     (config files, opening sessions). When stacked across nested
 *     levels, parent's @c pre_run runs before child's.
 */
typedef void (*AxlPreRunFunc)(AxlArgs *args) AXL_CB_NOEXCEPT;

/**
 * @brief A single node in the args tree. Same type at every level —
 *     the root program, an inner branch ("category"), and a leaf
 *     verb all use it.
 *
 * A node is one of three shapes:
 *   - **Leaf**: `handler` set, `verbs` NULL. Positionals and
 *     per-leaf flags consumed at this level; handler invoked once
 *     parsing completes.
 *   - **Branch**: `verbs` set (NULL-terminated array of child
 *     `AxlArgsNode`s), `handler` NULL. Positionals MUST be NULL on
 *     a branch — the first non-flag argument is the verb name. If
 *     no verb is supplied, the framework prints `--help`.
 *   - **Branch + default handler**: `verbs` AND `handler` both set.
 *     Same dispatch as Branch when the user supplies a verb;
 *     when no verb is supplied (just branch-level flags or no
 *     args at all), `handler` runs as the no-verb default. Useful
 *     for the `mytool bios` → "print summary" pattern (`bios` has
 *     subverbs but defaults to a summary action). Positionals
 *     still MUST be NULL — the handler runs with parsed flags
 *     only. An unknown verb still errors; the handler is not a
 *     catch-all.
 *
 * A node with neither `handler` nor `verbs` is a configuration
 * error and the parser exits non-zero before invoking anything.
 *
 * Designated initializers expected; zero defaults are sane.
 */
struct AxlArgsNode {
    const char           *name;          ///< program name at root, verb name at depth
    const char           *help;          ///< one-line description (shown in --help)
    const AxlArgDesc     *flags;         ///< per-node flags, NULL-terminated; may be NULL
    const AxlArgDesc     *positionals;   ///< leaf only (positional args, NULL-terminated)
    const AxlArgsNode    *verbs;         ///< branch only (child nodes, zero-entry-terminated)
    AxlVerbHandler        handler;       ///< leaf only
    AxlPreRunFunc         pre_run;       ///< optional, runs at this level top-down
    void                 *user_data;     ///< per-node; descendants inherit nearest non-NULL

    /// Optional free-form text printed in `--help` BEFORE the
    /// auto-generated `Usage:` line (and the per-section blocks
    /// that follow it). Use for a multi-paragraph description,
    /// usage examples, environment-variable list, or anything
    /// that doesn't fit on the single-line help summary.
    /// Per-node: each level's `--help` uses its own prolog;
    /// `mytool --help` shows the root node's, `mytool bios --help` shows
    /// the bios node's. NULL = nothing printed (default).
    ///
    /// Whitespace policy: printed verbatim, then the framework
    /// adds a single trailing blank line as a separator before
    /// `Usage:`. Don't include leading or trailing newlines
    /// yourself — the framework handles separation.
    const char           *help_prolog;

    /// Optional free-form text printed in `--help` AFTER all
    /// auto-generated sections (Usage, Verbs / Flags,
    /// Arguments). Standard place for "see also" pointers,
    /// "report bugs to ..." footers, links to external docs,
    /// version stamps, etc. Per-node like help_prolog;
    /// NULL = nothing printed.
    ///
    /// Whitespace policy: same as help_prolog — the
    /// framework prepends a single blank-line separator and
    /// appends a single trailing newline. Consumer should not
    /// include leading or trailing newlines.
    const char           *help_epilog;

    /// When true ON THE ROOT NODE, verb / sub-verb name matching is
    /// case-insensitive throughout the whole command tree: `do CDUMP`,
    /// `do Cdump`, and `do cdump` all resolve a node declared `CDUMP`, and
    /// likewise at every nested level (`do bios MAP` == `do BIOS map`). Only
    /// the flag on the ROOT is consulted; setting it on an inner node has no
    /// effect. Default false = exact-case matching (the existing behavior), so
    /// existing tools are unaffected — opt in for a legacy CLI that is wholly
    /// case-insensitive (e.g. the Dell `do` tool).
    ///
    /// ONLY verb-name matching is relaxed. Positional values, flag values, and
    /// flag names keep their original case (`sysid D`, `-o:File.txt` pass
    /// through verbatim); a positional declared `AXL_ARG_CHOICE` still honors
    /// its own `choices_case_insensitive`. Node names display in their DECLARED
    /// case in `--help`; only the match is case-folded.
    bool                  case_insensitive;

    /// When true ON THE ROOT NODE, the flag tokenizer also accepts a compact,
    /// DOS / legacy-CLI option style tree-wide — for porting a CLI whose
    /// scripts use colon and slash flags without hand-rolling a pre-stripper.
    /// Opt-in; default false = strict GNU-style parsing (unchanged). Adds:
    ///   - a colon value separator: `--name:value` (like `--name=value`) and
    ///     `-x:value` (short flag + value);
    ///   - an attached short value: `-xvalue` / `/xvalue` (== `-x value`);
    ///   - a `/` flag prefix for single-char SHORT flags (DOS style): `/x`,
    ///     `/x:value`, `/xvalue` — e.g. `/s`, `/sVarName`.
    /// The default grammar (`--name=value`, `-x value`, `-x`) still works.
    /// `/` introduces a SHORT flag only — there is no long `/name` form; use
    /// `-` / `--` for long names. Flag *values* keep their case regardless.
    /// NOTE: with this on, a token starting with `/` is parsed as a flag, so
    /// don't enable it for a tool whose positionals begin with `/`. Like
    /// `case_insensitive`, only the ROOT node's flag is consulted.
    bool                  compact_flags;
};

// ---------------------------------------------------------------------------
// Entry point
// ---------------------------------------------------------------------------

/**
 * @brief Parse @p argv against @p root and dispatch to the matching
 *     leaf handler.
 *
 * Behaviour:
 *  - `--help` / `-h` at any level prints the auto-generated help for
 *    that level to stdout and returns 0.
 *  - Unknown flags / unknown verbs / missing required positionals /
 *    out-of-range typed args print a breadcrumb-prefixed error to
 *    stdout, then a blank line and that level's help, and return 1.
 *  - Successful dispatch returns whatever the leaf handler returned.
 *  - axl_args_run_status() (or axl_args_last_status() afterwards) names
 *    the failure kind: a stable #AxlArgsStatus code beside the printed
 *    message, for a caller or a test that must not depend on the wording.
 *
 * Return value is **POSIX exit-code shaped**, not AxlStatus —
 * tools doing `return axl_args_run(...)` from main propagate it as
 * the process exit code, so 0/1/2 follow shell convention rather
 * than the negative-value AxlStatus scheme. Handlers should likewise
 * return process-exit-shaped ints (0 success, non-zero failure).
 *
 * @return handler return value, 0 on `--help`, 1 on parse error.
 */
int
axl_args_run(
    int                    argc,
    char                 **argv,
    const AxlArgsNode     *root
);

/**
 * @brief axl_args_run(), also reporting why a command line was refused.
 *
 * Identical to axl_args_run() -- same parsing, output and return value --
 * and stores the run's #AxlArgsStatus in @a status: #AXL_ARGS_OK when the
 * command line parsed (its handler ran, whatever the handler returned, or
 * help was printed), otherwise the code naming the failure it printed and
 * returned 1 for. A handler's own non-zero return is not a parse failure
 * and leaves #AXL_ARGS_OK.
 *
 * @return as axl_args_run().
 */
int
axl_args_run_status(
    int                    argc,     ///< argument count
    char                 **argv,     ///< argument vector
    const AxlArgsNode     *root,     ///< root node of the command tree
    AxlArgsStatus         *status    ///< [out] the run's status; may be NULL
);

/**
 * @brief The status of the most recent axl_args_run() or
 *     axl_args_run_status() to return.
 *
 * For a caller that cannot change how the run is invoked (a test driving a
 * tool's `main`). Each run sets it as it returns, so a handler that itself
 * runs a nested command line overwrites it only until the outer run
 * returns and sets its own. #AXL_ARGS_OK before any run. Where the run is
 * yours to call, prefer axl_args_run_status(): nothing that runs between
 * the call and the read can change its answer.
 *
 * @return the status of the most recent run to return.
 */
AxlArgsStatus
axl_args_last_status(
    void
);

/**
 * @brief The stable spelling of an #AxlArgsStatus, for logs and test
 *     output: the enumerator's name without its `AXL_ARGS_` prefix, in
 *     lower case with dashes (`AXL_ARGS_UNKNOWN_FLAG` -> `"unknown-flag"`,
 *     #AXL_ARGS_OK -> `"ok"`).
 *
 * @return a static string, never NULL: `"invalid"` for a value that is not
 *     an #AxlArgsStatus.
 */
const char *
axl_args_status_name(
    AxlArgsStatus  status  ///< code to name
);

/**
 * @brief Remove @p argv[i] in place, shifting the tail down.
 *
 * The argv-surgery primitive for a hand-rolled pre-stripper: a tool that
 * consumes its own flags before @ref axl_args_run (colon/slash options,
 * capture markers, launcher directives) drops each matched slot with this,
 * leaving a compacted `argv` the framework then parses cleanly.
 *
 * Shifts `argv[i+1 .. *argc-1]` down one, writes `NULL` at the new
 * `argv[*argc-1]` so the vector stays NULL-terminated at its (now shorter)
 * end, and decrements `*argc`. The dropped pointer is not freed — argv
 * slots are borrowed (they point into the program's argument storage), so
 * ownership is the caller's, unchanged.
 *
 * No-op (nothing changed) when @p argc or @p argv is NULL, or @p i is out
 * of range `[0, *argc)` — so a scan that computes @p i from a not-found
 * search can pass it through without a separate bounds check.
 */
void
axl_argv_drop(
    int    *argc,   ///< [in,out] argument count; decremented on a valid drop
    char  **argv,   ///< argument vector, NULL-terminated at argv[*argc]
    int     i       ///< index to remove; out-of-range is a no-op
);

// ---------------------------------------------------------------------------
// Accessors (called from inside a handler)
// ---------------------------------------------------------------------------

/**
 * @brief Get a string-valued flag or positional by name.
 *
 * Returns the parsed value, the descriptor's @c default_value if the
 * arg was unset, or NULL if no such name exists at this level OR
 * any ancestor level (parent walk).
 */
const char *
axl_args_get_string(
    AxlArgs    *args,
    const char *name
);

/**
 * @brief Whether a flag or positional was given in the parsed argv, as
 *     opposed to absent or only defaulted. Walks parents like the getters.
 *
 * The way a caller layers its own configuration between a flag's default
 * and the command line: a value from a file applies only where this is
 * false. "The parsed argv" is whatever axl_args_run() was handed -- the
 * Shell command line for an application, the LoadOptions string for a
 * driver.
 *
 * It reads the same slot the axl_args_get_* accessors read: the nearest
 * level, walking from @p args up through its parents, that DECLARES
 * @p name -- so a child's flag shadows a parent's of the same name, and a
 * parent's flag given on the command line is not reported for a child that
 * redeclares it unset.
 *
 * Counts as given: any value at all, including one equal to the
 * @c default_value; an explicit false for a boolean (`--flag=false`, or
 * `-f:false` / `-ffalse` in compact mode); a flag given more than once (the getters read
 * its last value); for an `AXL_ARG_MULTI` flag, at least one occurrence.
 * There is no `--no-` negated form to account for.
 *
 * @return true when @p name was given; false when absent, unknown, or
 *     NULL @p args / @p name.
 */
bool
axl_args_is_set(
    AxlArgs    *args,   ///< parsed argument set
    const char *name    ///< flag or positional name
);

/**
 * @brief Get a boolean flag value by name. Defaults to false when
 *     unset and no @c default_value is configured. Walks parents.
 */
bool
axl_args_get_bool(
    AxlArgs    *args,
    const char *name
);

/**
 * @brief Get an unsigned-integer flag or positional by name.
 *
 * Returns the parsed value (already validated against @c min / @c max
 * by the framework), or 0 if unset / unknown name. Walks parents.
 */
uint64_t
axl_args_get_uint(
    AxlArgs    *args,
    const char *name
);

/**
 * @brief Get a signed-integer flag or positional by name. (Only
 *     `AXL_ARG_S64` is supported.) Returns 0 if unset / unknown.
 *     Walks parents.
 */
int64_t
axl_args_get_int(
    AxlArgs    *args,
    const char *name
);

/**
 * @brief Read a string-typed arg and parse it as `base[+offset]`.
 *
 * Convenience over `axl_args_get_string` + axl_strtou64_with_offset. Suited for tools that accept
 * register/memory addresses in a single token like `0x1000+0x50`
 * across many verbs — the descriptor is declared as
 * `AXL_ARG_STRING` and this accessor handles the parse so each
 * handler doesn't repeat it.
 *
 * Walks parents like the other accessors. The descriptor's
 * @c default_value (if set) is used when the arg was unset.
 *
 * Note: unlike axl_args_get_uint (which returns the value
 * directly with 0 on miss), this accessor returns
 * @c AXL_OK / @c AXL_ERR — there is no in-band sentinel for a
 * `uint64_t` parse failure, and 0 is a legitimate result.
 *
 * @return AXL_OK on success (with @a out_value populated),
 *     AXL_ERR if the arg is missing, unset with no default, or
 *     fails to parse.
 */
int
axl_args_get_uint_offset(
    AxlArgs    *args,       ///< parsed argument set
    const char *name,       ///< flag or positional name
    uint64_t   *out_value   ///< [out] base + offset
);

/**
 * @brief Number of variadic positional arguments collected at this
 *     level (only meaningful when the leaf's positional descriptor
 *     used `AXL_ARG_MULTI` as its tail entry).
 */
int
axl_args_get_pos_count(
    AxlArgs *args
);

/**
 * @brief Get a variadic positional argument by index. NULL if out
 *     of range. Use after the named positionals have been consumed
 *     (the variadic tail starts at index 0 of this view).
 */
const char *
axl_args_get_pos(
    AxlArgs *args,
    int      index
);

/**
 * @brief Number of times a `AXL_ARG_MULTI` flag was specified.
 *     Walks parents (so a leaf can inspect a `--include` repeatable
 *     declared on the root).
 */
int
axl_args_get_multi_count(
    AxlArgs    *args,
    const char *name
);

/**
 * @brief Get the n-th value of a repeatable (`AXL_ARG_MULTI`) flag,
 *     or NULL if @p index >= count or the flag was never specified.
 *     Walks parents.
 */
const char *
axl_args_get_multi(
    AxlArgs    *args,
    const char *name,
    int         index
);

/**
 * @brief Return the nearest non-NULL @c user_data found by walking
 *     from this node up to the root. NULL if no node set one.
 */
void *
axl_args_user_data(
    AxlArgs *args
);

/**
 * @brief Return the program name (the root node's @c name).
 */
const char *
axl_args_program_name(
    AxlArgs *args
);

/**
 * @brief Print the auto-generated help for this node to stdout.
 *     Useful when a handler wants to surface help on bad input it
 *     detects itself.
 */
void
axl_args_print_help(
    AxlArgs *args
);

#ifdef __cplusplus
}
#endif

#endif /* AXL_ARGS_H */
