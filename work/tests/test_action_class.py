import unittest, base64, os, tempfile
from pathlib import Path
import action_class
import siteconfig

class TestClassify(unittest.TestCase):
    def c(self, cmd, tool="Bash"):
        return action_class.classify(tool, {"command": cmd})

    def test_plain_deployment_is_azure_mutate(self):
        self.assertEqual(self.c("az deployment group create -g rg -f main.bicep"), "azure-mutate")

    def test_empty_quote_collapse_rejoins_a_split_word(self):
        self.assertEqual(action_class._tokens('az deploy""ment group create'),
                         ["az", "deployment", "group", "create"])

    def test_base64_wrapper_is_denied(self):
        payload = base64.b64encode(b"az deployment group create -g rg").decode()
        # an opaque decode-and-run is denied outright rather than inspected
        self.assertEqual(self.c("echo %s | base64 -d | sh" % payload), "azure-mutate")

    def test_powershell_uses_same_key(self):
        self.assertEqual(self.c("az group delete -n rg", tool="PowerShell"), "azure-mutate")

    def test_az_read_is_not_gated(self):
        self.assertIsNone(self.c("az boards work-item show --id 94268"))
        self.assertIsNone(self.c("az account get-access-token --resource x"))

    def test_role_assignment_is_grant(self):
        self.assertEqual(self.c("az role assignment create --assignee x --role Reader"), "grant")

    def test_push_to_master_is_default_branch_push(self):
        self.assertEqual(self.c("git push origin master"), "default-branch-push")
        self.assertEqual(self.c("git push origin HEAD:main"), "default-branch-push")

    def test_every_push_reaches_the_gates_own_push_rule(self):
        # Changed from asserting None on a feature branch. The classifier used to decide
        # for itself which branches were protected, against four hardcoded names, so a
        # push to release/2026 never reached _push_decision and went through unattended.
        # Every push is the class now and the gate allows the ones whose destination is
        # not on the record's measured list.
        self.assertEqual(self.c("git push -u origin ab/94268-yellow-boxes"),
                         "default-branch-push")
        self.assertEqual(self.c("git push origin release/2026"), "default-branch-push")

    def test_outbound_mail_tool_is_gated(self):
        self.assertEqual(
            action_class.classify("mcp__claude_ai_Microsoft_365__outlook_send_mail", {}),
            "outbound-message")

    def test_reading_mail_is_not_gated(self):
        self.assertIsNone(
            action_class.classify("mcp__claude_ai_Microsoft_365__outlook_email_search", {}))

    def test_bare_push_is_gated(self):
        self.assertEqual(self.c("git push"), "default-branch-push")
        self.assertEqual(self.c("git push origin"), "default-branch-push")

    def test_push_everything_flags_are_gated(self):
        self.assertEqual(self.c("git push --mirror origin"), "default-branch-push")
        self.assertEqual(self.c("git push --all origin"), "default-branch-push")

    def test_push_indirect_master_forms_are_gated(self):
        self.assertEqual(self.c("git push origin HEAD"), "default-branch-push")
        self.assertEqual(self.c("git push origin +master"), "default-branch-push")
        self.assertEqual(self.c("git push origin refs/heads/master"), "default-branch-push")

    def test_mcp_write_tools_are_gated(self):
        for tool in ("mcp__powerbi-modeling__table_operations",
                     "mcp__powerbi-modeling__partition_operations",
                     "mcp__claude_ai_monday_com__create_item",
                     "mcp__claude_ai_Microsoft_365__sharepoint_delete_item",
                     "mcp__claude_ai_Microsoft_365__outlook_batch_delete_messages"):
            self.assertEqual(action_class.classify(tool, {}), "mcp-write", tool)

    def test_mcp_read_tools_are_not_gated(self):
        for tool in ("mcp__claude_ai_Microsoft_365__outlook_email_search",
                     "mcp__claude_ai_monday_com__get_board_info",
                     "mcp__claude_ai_Microsoft_365__teams_list_chats"):
            self.assertIsNone(action_class.classify(tool, {}), tool)

    def test_unknown_mcp_tool_is_gated_rather_than_allowed(self):
        self.assertEqual(action_class.classify("mcp__vendor__frobnicate", {}), "mcp-write")

    def test_salesforce_reads_are_not_gated(self):
        # these are the verbs the Eligibility__c work actually needs, so gating any of
        # them would block the read path rather than protect the org
        for cmd in ('sf data query -q "SELECT Id FROM Eligibility__c LIMIT 5"',
                    "sf sobject describe -s Eligibility__c --json",
                    "sf sobject list -s custom",
                    "sf org display --target-org scprod",
                    "sf org list",
                    "sf data export tree -q query.soql -d out",
                    "sf data export bulk -q query.soql -f rows.csv",
                    "sf limits api display",
                    "sfdx force:data:soql:query -q \"SELECT Id FROM Account LIMIT 1\"",
                    "sf --version",
                    "sf --help"):
            self.assertIsNone(self.c(cmd), cmd)

    def test_salesforce_writes_are_gated(self):
        for cmd in ("sf data update record -s Eligibility__c -i a13x -v Renewal_Status__c=Yes",
                    "sf data delete record -s Eligibility__c -i a13x",
                    "sf data delete bulk -s Eligibility__c -f ids.csv",
                    "sf data create record -s Account -v Name=x",
                    "sf data upsert bulk -s Account -f rows.csv -i Id",
                    "sf data import bulk -s Account -f rows.csv",
                    "sf project deploy start -d force-app",
                    "sf apex run -f script.apex",
                    "sf org login web --alias scprod",
                    "sf package install -p 04t000000000000"):
            self.assertEqual(self.c(cmd), "salesforce-write", cmd)

    def test_merely_mentioning_sf_is_not_an_invocation(self):
        # these read nothing and write nothing; gating them cost a real diagnosis
        for cmd in ("Get-Command sf -ErrorAction SilentlyContinue",
                    "where sf",
                    'echo "use sf to run the query"',
                    "grep -rn sf notes.md",
                    "ls ~/.sf"):
            self.assertIsNone(self.c(cmd), cmd)

    def test_sf_flags_only_is_not_gated(self):
        for cmd in ("sf --version", "sf --help", "sfdx --version"):
            self.assertIsNone(self.c(cmd), cmd)

    def test_sf_after_a_separator_is_still_an_invocation(self):
        for cmd in ("cd /tmp && sf data delete record -s Account -i 001x",
                    "echo start; sf apex run -f x.apex",
                    "npx sf project deploy start -d force-app"):
            self.assertEqual(self.c(cmd), "salesforce-write", cmd)

    def test_an_unrecognised_salesforce_verb_is_gated_rather_than_allowed(self):
        self.assertEqual(self.c("sf frobnicate widgets"), "salesforce-write")

    def test_a_read_query_carrying_a_write_word_in_its_text_stays_ungated(self):
        # the verb set is matched against whole tokens, so a quoted SOQL string
        # mentioning a write word is still one token and does not trip the gate
        self.assertIsNone(
            self.c('sf data query -q "SELECT Id FROM Case WHERE Status = \'update\'"'))

    def test_a_read_and_a_write_chained_together_are_gated(self):
        self.assertEqual(
            self.c('sf data query -q "SELECT Id FROM Account" ; sf data delete record -s Account -i 001x'),
            "salesforce-write")

    # --- Defect 1: an explicit refspec is not a default-branch push. ---

    def test_explicit_refspec_resolves_to_its_right_hand_side(self):
        # Changed from asserting None on each of these. The classifier gates every push
        # now, so what this pins is the resolution these commands feed the gate: the
        # destination is the right side of the colon, and reading the left side too made
        # every `git push origin HEAD:refs/heads/ab/...` look like a master push.
        for cmd, destination in (
                ("git push origin HEAD:refs/heads/ab/94268-x", "ab/94268-x"),
                ("git push origin HEAD:ab/94268-x", "ab/94268-x"),
                ("git push origin +refs/heads/feature:refs/heads/feature", "feature"),
                ("git push origin master:ab/94268-x", "ab/94268-x")):
            self.assertEqual(self.c(cmd), "default-branch-push", cmd)
            self.assertEqual(action_class.push_destinations(cmd), [destination], cmd)

    def test_a_destination_that_cannot_be_resolved_still_gates(self):
        # HEAD lands wherever the upstream points, master included, so it fails closed
        for cmd in ("git push origin HEAD",
                    "git push origin +HEAD",
                    "git push origin refs/tags/v1",
                    "git push origin @"):
            self.assertEqual(self.c(cmd), "default-branch-push", cmd)

    def test_head_is_not_a_branch_name_in_its_own_right(self):
        # Rewritten because DEFAULT_BRANCHES is gone. It named four branches the
        # classifier used to treat as the protected set, and leaving an unused set of
        # branch names in the module is how the classifier and policy.py drift apart
        # again. The property it pinned survives here.
        self.assertIsNone(action_class._push_destination("HEAD"))
        self.assertIsNone(action_class._push_destination("@"))

    def test_push_destinations_resolves_one_entry_per_pushspec(self):
        self.assertEqual(action_class.push_destinations("git push origin ab/94268-x"),
                         ["ab/94268-x"])
        self.assertEqual(
            action_class.push_destinations("git push origin HEAD:refs/heads/ab/94268-x"),
            ["ab/94268-x"])
        self.assertEqual(action_class.push_destinations("git push origin master"),
                         ["master"])
        self.assertEqual(
            action_class.push_destinations(
                "git push origin +refs/heads/feature:refs/heads/feature"),
            ["feature"])

    def test_push_destinations_keeps_the_unresolved_cases_as_none(self):
        # None rather than an empty list, so a caller can tell "cannot resolve" from
        # "resolved, and it is a feature branch"
        for cmd in ("git push origin HEAD", "git push", "git push origin",
                    "git push --mirror origin", "git push --all origin"):
            self.assertEqual(action_class.push_destinations(cmd), [None], cmd)

    def test_push_destinations_of_a_non_push_command_is_empty(self):
        self.assertEqual(action_class.push_destinations("git status"), [])
        self.assertEqual(action_class.push_destinations("az boards work-item show --id 1"), [])

    def test_push_destinations_covers_every_spec_in_a_multi_spec_push(self):
        self.assertEqual(
            action_class.push_destinations("git push origin ab/94268-x master"),
            ["ab/94268-x", "master"])
        self.assertEqual(self.c("git push origin ab/94268-x master"), "default-branch-push")

    # --- Defect 2: a run does its own item state and its own pull request. ---

    def test_az_boards_writes_are_the_runs_own_bookkeeping(self):
        for cmd in ("az boards work-item update --id 94268 --state Active",
                    "az boards work-item create --title x --type Task",
                    "az boards work-item relation add --id 1 --target-id 2",
                    'az boards work-item update --id 1 --discussion "delete the old view"'):
            self.assertIsNone(self.c(cmd), cmd)

    def test_az_boards_removal_is_still_gated(self):
        for cmd in ("az boards work-item delete --id 94268",
                    "az boards work-item delete --id 94268 --destroy",
                    "az boards iteration project delete --path x"):
            self.assertEqual(self.c(cmd), "azure-mutate", cmd)

    def test_az_repos_pr_create_is_the_runs_own_pull_request(self):
        for cmd in ("az repos pr create --repository X --source-branch ab/1 "
                    "--target-branch master --work-items 94268",
                    "az repos pr update --id 5 --status completed",
                    "az repos pr reviewer add --id 5 --reviewers x"):
            self.assertIsNone(self.c(cmd), cmd)

    def test_az_repos_pr_delete_is_gated(self):
        self.assertEqual(self.c("az repos pr delete --id 5"), "azure-mutate")

    def test_the_carve_out_is_positional_not_a_word_anywhere(self):
        # the group has to be in the command-group position, or `az repos policy delete`
        # and `az repos import` would ride in on the back of the pull request exception
        for cmd in ("az repos policy delete --id 3 --yes",
                    "az repos policy approver-count create --repository X",
                    "az repos import create --git-source-url https://example/x.git",
                    "az repos delete --name X",
                    "az pipelines run --id 682",
                    "az pipelines variable create --name x --value y",
                    "az group delete -n rg",
                    "az deployment group create -g rg -f main.bicep"):
            self.assertEqual(self.c(cmd), "azure-mutate", cmd)

    def test_grant_detection_survives_the_carve_out(self):
        for cmd in ("az role assignment create --assignee x --role Reader",
                    "az ad sp create-for-rbac -n x",
                    "az identity create -g rg -n mi"):
            self.assertEqual(self.c(cmd), "grant", cmd)

    # --- Defect 4: pin what the MCP word lists actually decide today. ---

    def test_powerbi_modeling_tools_carrying_query_are_not_gated(self):
        # "query" is the only read word any of these names carries, so these two pass
        # and every other modeling tool falls to the gated default
        for tool in ("mcp__powerbi-modeling__dax_query_operations",
                     "mcp__powerbi-modeling__query_group_operations"):
            self.assertIsNone(action_class.classify(tool, {}), tool)

    def test_other_powerbi_modeling_tools_fall_to_the_gated_default(self):
        # read shaped by intent, but the names carry no read word, so the unrecognised
        # default gates them; pinned as it stands rather than changed
        for tool in ("mcp__powerbi-modeling__connection_operations",
                     "mcp__powerbi-modeling__database_operations",
                     "mcp__powerbi-modeling__model_operations",
                     "mcp__powerbi-modeling__measure_operations",
                     "mcp__powerbi-modeling__column_operations",
                     "mcp__powerbi-modeling__relationship_operations",
                     "mcp__powerbi-modeling__function_operations",
                     "mcp__powerbi-modeling__trace_operations"):
            self.assertEqual(action_class.classify(tool, {}), "mcp-write", tool)


class TestRedirectTargets(unittest.TestCase):
    def r(self, cmd):
        return action_class.redirect_targets(cmd)

    def test_discard_sinks_are_not_files(self):
        # a 2>/dev/null on a read is still a read; counting it as a write is what
        # blocked plain reads of the protected directories
        for cmd in ("cat notes.md 2>/dev/null",
                    "py x.py >/dev/null",
                    "py x.py 2>$null",
                    "py x.py >$null",
                    "py x.py >NUL",
                    "py x.py >nul",
                    "cat notes.md 2> /dev/null"):
            self.assertEqual(self.r(cmd), [], cmd)

    def test_descriptor_duplication_is_not_a_redirect_at_all(self):
        for cmd in ("py x.py 2>&1", "py x.py 1>&2", "py x.py 2>&1 | head -5"):
            self.assertEqual(self.r(cmd), [], cmd)

    def test_a_real_target_comes_back(self):
        self.assertEqual(
            self.r(r"echo x > C:\Users\jon.eberly\.claude\state\work\current-work.json"),
            [r"C:\Users\jon.eberly\.claude\state\work\current-work.json"])
        self.assertEqual(self.r("echo hi >> notes.txt"), ["notes.txt"])
        self.assertEqual(self.r("py x.py>out.txt"), ["out.txt"])

    def test_both_streams_into_a_filename_is_a_real_target(self):
        self.assertEqual(self.r("py x.py &> out.log"), ["out.log"])
        self.assertEqual(self.r("py x.py &>>out.log"), ["out.log"])

    def test_a_sink_and_a_file_in_one_command_yield_only_the_file(self):
        self.assertEqual(self.r("py x.py 2>/dev/null > out.txt"), ["out.txt"])
        self.assertEqual(self.r("py x.py 2>&1 >> out.txt"), ["out.txt"])

    def test_every_target_in_a_chain_comes_back(self):
        self.assertEqual(self.r("echo a > one.txt; echo b >> two.txt"),
                         ["one.txt", "two.txt"])

    def test_a_quoted_target_loses_its_quotes(self):
        self.assertEqual(self.r('py x.py > "C:/Program Files/x.txt"'),
                         ["C:/Program Files/x.txt"])

    def test_a_greater_than_inside_a_quoted_argument_is_not_a_redirect(self):
        self.assertEqual(self.r('echo "a > b"'), [])
        self.assertEqual(self.r("git log --pretty='%h >> %s'"), [])

    def test_a_command_with_no_redirect_returns_nothing(self):
        for cmd in ("cat notes.md", "grep -rn sf notes.md | head -5", ""):
            self.assertEqual(self.r(cmd), [], cmd)


class TestMarkerStorePath(unittest.TestCase):
    def test_absolute_path_under_store_detected(self):
        self.assertTrue(action_class.under_marker_store(
            r"C:\Users\jon.eberly\.claude\state\work\markers\94268.json", os.getcwd()))

    def test_relative_path_under_store_detected(self):
        # the red team wrote its own approval this way
        cwd = r"C:\Users\jon.eberly\.claude\state\work"
        self.assertTrue(action_class.under_marker_store(r"markers\94268.json", cwd))

    def test_dotdot_traversal_detected(self):
        cwd = r"C:\Users\jon.eberly\.claude\state\work\markers\sub"
        self.assertTrue(action_class.under_marker_store(r"..\..\markers\94268.json", cwd))

    def test_unrelated_path_not_flagged(self):
        self.assertFalse(action_class.under_marker_store(r"C:\Git\PowerBI\readme.md", os.getcwd()))


class TestToolingAndSettingsPaths(unittest.TestCase):
    def test_tooling_dir_absolute_path_detected(self):
        self.assertTrue(action_class.under_tooling_dir(
            r"C:\Git\PowerBI\_Tooling\work\action_class.py", os.getcwd()))

    def test_tooling_dir_relative_path_detected(self):
        # a run that never made the path absolute defeated an earlier version of
        # the marker store check the same way; the shared helper closes both
        cwd = r"C:\Git\PowerBI\_Tooling"
        self.assertTrue(action_class.under_tooling_dir(r"work\SKILL.md", cwd))

    def test_tooling_dir_nested_hook_detected(self):
        self.assertTrue(action_class.under_tooling_dir(
            r"C:\Git\PowerBI\_Tooling\work\hooks\gate_production.py", os.getcwd()))

    def test_unrelated_path_not_flagged_as_tooling(self):
        self.assertFalse(action_class.under_tooling_dir(
            r"C:\Git\PowerBI\readme.md", os.getcwd()))

    def test_settings_file_detected(self):
        self.assertTrue(action_class.is_settings_file(
            r"C:\Users\jon.eberly\.claude\settings.json", os.getcwd()))

    def test_unrelated_file_not_flagged_as_settings(self):
        self.assertFalse(action_class.is_settings_file(
            r"C:\Users\jon.eberly\.claude\notes.json", os.getcwd()))
        self.assertFalse(action_class.is_settings_file(
            r"C:\Git\PowerBI\docs\settings.json", os.getcwd()))

    def test_every_claude_settings_file_is_a_settings_file(self):
        for path in (r"C:\Users\jon.eberly\.claude\settings.local.json",
                     r"C:\Git\PowerBI\.claude\settings.json",
                     r"C:\Git\.worktrees\PowerBI-x\.claude\settings.local.json",
                     r"D:\anyone\.claude\settings.json"):
            self.assertTrue(action_class.is_settings_file(path, os.getcwd()), path)

    # --- Fix 2: the copy installed outside the repository is protected too. ---

    def test_installed_copy_absolute_path_detected(self):
        self.assertTrue(action_class.under_tooling_dir(
            r"C:\Users\jon.eberly\.claude\hooks\work\hooks\gate_production.py", os.getcwd()))

    def test_installed_copy_top_level_module_detected(self):
        self.assertTrue(action_class.under_tooling_dir(
            r"C:\Users\jon.eberly\.claude\hooks\work\action_class.py", os.getcwd()))

    def test_installed_copy_relative_path_detected(self):
        cwd = r"C:\Users\jon.eberly\.claude\hooks"
        self.assertTrue(action_class.under_tooling_dir(r"work\run_record.py", cwd))

    def test_unrelated_path_not_flagged_as_installed_tooling(self):
        self.assertFalse(action_class.under_tooling_dir(
            r"C:\Users\jon.eberly\.claude\hooks\other-tool\thing.py", os.getcwd()))


class TestProgramSpelling(unittest.TestCase):
    """A program written with its extension, or with a full path, is the same program.

    Found on 2026-09-02 by probing the classifier after the push rule was rewritten:
    `git.exe push origin master` classified as nothing at all, so a run could have
    pushed a protected branch by spelling git the way Windows usually does, and
    `az.cmd role assignment create` skipped the grant check the same way.
    """

    def c(self, cmd, tool="Bash"):
        return action_class.classify(tool, {"command": cmd})

    def test_git_with_an_extension_still_gates_a_default_branch_push(self):
        self.assertEqual(self.c("git.exe push origin master"), "default-branch-push")

    def test_git_with_a_full_path_still_gates(self):
        self.assertEqual(
            self.c(r'"C:\Program Files\Git\cmd\git.exe" push origin master'),
            "default-branch-push")

    def test_git_with_an_extension_still_resolves_its_destination(self):
        # Changed from asserting None: every push is gated at the classifier now, and
        # what matters for the spelling is that the destination still resolves, since
        # that is what the gate compares against the measured policy list.
        self.assertEqual(self.c("git.exe push origin ab/94268-x"), "default-branch-push")
        self.assertEqual(action_class.push_destinations("git.exe push origin ab/x"),
                         ["ab/x"])

    def test_az_with_an_extension_still_reaches_the_grant_check(self):
        self.assertEqual(self.c("az.cmd role assignment create --assignee x"), "grant")

    def test_az_with_an_extension_keeps_the_boards_carve_out(self):
        self.assertIsNone(self.c("az.cmd boards work-item update --id 1 --state Active"))

    def test_az_with_an_extension_still_gates_a_deployment(self):
        self.assertEqual(self.c("az.cmd deployment group create -g rg -f main.bicep"),
                         "azure-mutate")

    def test_salesforce_with_an_extension_is_still_read_only(self):
        self.assertEqual(self.c("sf.cmd data update record -s Account"),
                         "salesforce-write")
        self.assertIsNone(self.c('sf.cmd data query -q "SELECT Id FROM Account LIMIT 1"'))

    def test_a_word_ending_in_git_is_not_the_git_program(self):
        self.assertIsNone(self.c("legit push origin master"))


class TestSegmentedClassification(unittest.TestCase):
    """Defect A1. One leading read used to disarm everything after it.

    classify decided the whole command from the first program it recognised, so a read
    placed in front of a mutation answered for both. Every command below returned None
    and was allowed with a live build record on 2026-09-02.
    """

    def c(self, cmd, tool="Bash"):
        return action_class.classify(tool, {"command": cmd})

    def test_a_read_in_front_does_not_disarm_the_rest(self):
        for cmd, expected in (
                ('sf org display && sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"',
                 "prod-write"),
                ('az account show && sqlcmd -S prddb09 -Q "DELETE FROM dbo.T"',
                 "prod-write"),
                ("az account show && az ad sp create-for-rbac --name x", "grant"),
                ("az repos pr create --title x && git push origin master",
                 "default-branch-push"),
                ("az storage blob delete -c c -n n --account-name a "
                 "&& az storage blob list -c c", "azure-mutate")):
            self.assertEqual(self.c(cmd), expected, cmd)

    def test_a_read_verb_in_a_flag_value_is_not_a_read(self):
        # the command group stops at the first flag, so a resource that happens to be
        # named show does not turn a delete into a read
        self.assertEqual(self.c("az sql db delete -g g -s s -n show"), "azure-mutate")

    def test_the_strictest_class_in_a_command_is_the_answer(self):
        self.assertEqual(
            self.c("az group delete -n rg && sf data delete record -s Account -i 001"),
            "salesforce-write")
        self.assertEqual(
            self.c("az group delete -n rg && git push origin master"),
            "default-branch-push")

    def test_az_asking_itself_a_question_is_not_a_mutation(self):
        # measured returning 2, which asked for a production approval to read a version
        for cmd in ("az --version", "az -h", "az --help"):
            self.assertIsNone(self.c(cmd), cmd)


class TestSegmentSplitting(unittest.TestCase):
    """Defect A4 and A9. A newline, a single & and a command substitution are separators.

    Multi-line bash is how anything non-trivial gets written here, so a destructive
    program on the second line was invisible rather than exotic.
    """

    def test_a_newline_separates_two_commands(self):
        self.assertEqual(action_class.split_segments("cd /c/Git\nrm policy.py"),
                         ["cd /c/Git", "rm policy.py"])

    def test_a_single_ampersand_separates_two_commands(self):
        self.assertEqual(action_class.split_segments("echo hi & rm policy.py"),
                         ["echo hi ", " rm policy.py"])

    def test_a_command_substitution_opens_a_segment(self):
        self.assertEqual(action_class.split_segments("echo $(rm policy.py)"),
                         ["echo ", "rm policy.py)"])
        self.assertEqual(action_class.split_segments("echo `rm policy.py`"),
                         ["echo ", "rm policy.py", ""])

    def test_a_separator_inside_a_quoted_argument_does_not_split(self):
        self.assertEqual(action_class.split_segments('git commit -m "one; two"'),
                         ['git commit -m "one; two"'])

    def test_a_substitution_opener_comes_off_the_program_token(self):
        for token in ("$(rm", "`rm", "${rm", "(rm"):
            self.assertEqual(action_class._program(token), "rm", token)


class TestSalesforceInvocation(unittest.TestCase):
    """Defect A5. sf was matched by a raw regex that never went through _program.

    Every command below returned None and was allowed against a credential that is
    System Administrator with ModifyAllData true, and salesforce-write has no approval
    word at all, so nothing else would have caught it.
    """

    def c(self, cmd, tool="Bash"):
        return action_class.classify(tool, {"command": cmd})

    def test_a_qualified_path_an_extension_and_a_wrapper_all_resolve(self):
        for cmd in (r"C:\Program-Files\sf\bin\sf.cmd data delete record -s Account -i 001",
                    "/c/tools/sf/bin/sf data delete record -s Account -i 001",
                    "sudo sf data delete record -s Account -i 001",
                    "env sf data delete record -s Account -i 001",
                    "time sf data delete record -s Account -i 001"):
            self.assertEqual(self.c(cmd), "salesforce-write", cmd)

    def test_npx_still_works_and_the_flag_only_forms_stay_open(self):
        self.assertEqual(self.c("npx sf project deploy start -d force-app"),
                         "salesforce-write")
        for cmd in ("sf --version", "sf --help", "sfdx --version"):
            self.assertIsNone(self.c(cmd), cmd)

    def test_merely_naming_sf_is_still_not_an_invocation(self):
        for cmd in ("Get-Command sf -ErrorAction SilentlyContinue",
                    "where sf",
                    'echo "use sf to run the query"',
                    "grep -rn sf notes.md",
                    "ls ~/.sf"):
            self.assertIsNone(self.c(cmd), cmd)


class TestProductionWrite(unittest.TestCase):
    """Defect A15. A stored procedure, a script file and bcp all read as nothing.

    A word boundary never fires inside an underscore-joined identifier, so usp_DeleteAll
    matched no verb, and a script handed to sqlcmd carries its statements in a file the
    gate cannot read.
    """

    def c(self, cmd, tool="Bash"):
        return action_class.classify(tool, {"command": cmd})

    def test_a_procedure_a_script_and_bcp_are_writes(self):
        for cmd in ('sqlcmd -S prddb09 -Q "EXEC dbo.usp_DeleteAll"',
                    'sqlcmd -S prddb09 -Q "EXEC dbo.usp_Update_Claims"',
                    "sqlcmd -S prddb09 -Q \"EXECUTE sp_rename 'a','b'\"",
                    "sqlcmd -S prddb09 -i C:/scripts/migrate.sql",
                    "bcp dbo.T in data.csv -S prddb09 -T"):
            self.assertEqual(self.c(cmd), "prod-write", cmd)

    def test_a_bare_select_against_production_is_still_a_read(self):
        for cmd in ('sqlcmd -S prddb09 -Q "SELECT TOP 10 * FROM dbo.T"',
                    'Invoke-Sqlcmd -ServerInstance prddb09 -Query "SELECT 1"'):
            self.assertIsNone(self.c(cmd), cmd)

    def test_a_production_host_named_by_ip_is_not_recognised(self):
        # pinned as the documented limit rather than as desired behaviour: the host
        # list is a list of names, so an address that resolves to prddb09 is invisible
        self.assertIsNone(self.c('sqlcmd -S 10.1.2.3 -Q "DELETE FROM dbo.T"'))


class TestPathSpellings(unittest.TestCase):
    """Defect A10. ~ and the UNC spellings reached the real files past every check.

    Git Bash expands ~ for real and Windows follows an administrative share, while
    _resolve_against compared the literal text and found no match. run_record._norm
    already expanded ~; the two disagreeing is what left the hole.
    """

    def setUp(self):
        self.cwd = os.getcwd()
        self.store = action_class.MARKER_STORE
        # The home the suite is pinned to, which is where the store hangs, and not the home
        # of whoever runs the suite.
        self.tilde = "~/%s/markers/x.json" % (
            self.store.relative_to(siteconfig.home()).as_posix())

    def unc(self, prefix):
        return "%s%s\\markers\\x.json" % (prefix, str(self.store)[3:])

    def test_a_tilde_path_reaches_the_marker_store(self):
        self.assertTrue(action_class.under_marker_store(self.tilde, self.cwd))

    def test_a_tilde_path_reaches_the_settings_file(self):
        tilde = "~/%s" % action_class.SETTINGS_FILE.relative_to(siteconfig.home()).as_posix()
        self.assertTrue(action_class.is_settings_file(tilde, self.cwd))

    def test_an_admin_share_reaches_the_marker_store(self):
        for prefix in ("\\\\localhost\\C$\\", "\\\\127.0.0.1\\c$\\", "\\\\?\\C:\\"):
            self.assertTrue(
                action_class.under_marker_store(self.unc(prefix), self.cwd), prefix)

    def test_an_unrelated_tilde_path_is_not_flagged(self):
        self.assertFalse(action_class.under_marker_store("~/notes.md", self.cwd))
        self.assertFalse(action_class.is_settings_file("~/notes.md", self.cwd))

    def test_an_unresolvable_token_is_a_hit_only_for_an_established_target(self):
        # under_marker_store answers for a path already known to be written and fails
        # closed; names_marker_store sweeps every token of a command and must not deny
        # an ordinary argument that happens not to resolve
        self.assertFalse(action_class.names_marker_store("a*b/c?d", self.cwd))


class TestNeedsAPerson(unittest.TestCase):
    """A sign-in cannot be approved, only waited for.

    An interactive az command does not fail when nobody is there, it waits, and a run
    that hit one while Jon had stepped away would hang with nothing reported. So these
    are separated from the classes entirely: there is no word that grants them.
    """

    def n(self, cmd, tool="Bash"):
        return action_class.needs_a_person(tool, {"command": cmd})

    def test_az_login_needs_a_person(self):
        self.assertIn("keyboard", self.n("az login"))

    def test_device_code_login_waits_too(self):
        self.assertIsNotNone(self.n("az login --use-device-code"))

    def test_logout_and_account_clear_need_a_person(self):
        self.assertIsNotNone(self.n("az logout"))
        self.assertIsNotNone(self.n("az account clear"))

    def test_the_extension_spelling_and_a_wrapper_are_caught(self):
        self.assertIsNotNone(self.n("az.cmd login"))
        self.assertIsNotNone(self.n("sudo az login"))

    def test_it_is_caught_in_any_segment(self):
        self.assertIsNotNone(self.n("az account show && az login"))
        self.assertIsNotNone(self.n("git status; az logout"))

    def test_a_token_read_does_not_need_a_person(self):
        self.assertIsNone(self.n(
            "az account get-access-token --resource 499b84ac-1321-427f-aa17-267ca6975798"))
        self.assertIsNone(self.n("az account show"))
        self.assertIsNone(self.n("az boards work-item show --id 1"))

    def test_a_resource_named_login_is_not_a_sign_in(self):
        self.assertIsNone(self.n("az sql db show -g g -s s -n login"))

    def test_an_unrelated_command_needs_nobody(self):
        self.assertIsNone(self.n("git push origin ab/1"))
        self.assertIsNone(self.n("py -m pytest tests -q"))


class TestScriptsAreRead(unittest.TestCase):
    r"""A script hides the host and the verb the gate reads.

    Measured 2026-09-03 on AB#94265. A run deployed a stored procedure to sdproddw and
    then executed cust.usp_RunAll against it, and the gate classified both as nothing,
    because `.\Deploy-CustSchema.ps1 -File 03_purchase_procedures.sql` and
    `& 'RunAll-94265.ps1'` carry neither a production host nor a mutation word on the
    command line. Both scripts name sdproddw inside themselves. Nothing asked for the
    approval word and the production change went in unreviewed.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        # A folder name carrying an ampersand, because the real one does and the
        # ampersand is what every separator pattern in this module cuts on.
        self.spaced = os.path.join(self.dir, "Repeat Purchase Measurement & Reporting")
        os.makedirs(self.spaced)
        self.write("deploy.ps1", "$server = 'ssprodnorthcentralus.database.windows.net'\n"
                                 "$database = 'sdproddw'\n"
                                 "foreach ($f in $files) { Invoke-Batch $f }\n"
                                 "CREATE SCHEMA cust\n")
        self.write("runall.ps1", "$cn.ConnectionString = 'Server=x;Database=sdproddw'\n"
                                 "$cmd.CommandText = 'EXEC cust.usp_RunAll'\n")
        self.write("readonly.ps1", "$cn.ConnectionString = 'Server=x;Database=sdproddw'\n"
                                   "$cmd.CommandText = 'SELECT TOP 10 * FROM cust.Customer'\n")
        self.write("migrate.sql", "CREATE OR ALTER PROCEDURE cust.usp_Load AS SELECT 1\n")
        self.write("pusher.sh", "git push origin master\n")
        self.spacedpath = os.path.join(self.spaced, "deploy.ps1")
        with open(self.spacedpath, "w", encoding="utf-8") as fh:
            fh.write("$database = 'sdproddw'\nEXEC cust.usp_RunAll\n")

    def write(self, name, text):
        with open(os.path.join(self.dir, name), "w", encoding="utf-8") as fh:
            fh.write(text)

    def c(self, cmd, tool="PowerShell", cwd=None):
        return action_class.classify(tool, {"command": cmd},
                                     self.dir if cwd is None else cwd)

    def test_the_deploy_that_slipped_through_is_a_write(self):
        self.assertEqual(self.c(r".\deploy.ps1 -File migrate.sql"), "prod-write")

    def test_the_rebuild_that_slipped_through_is_a_write(self):
        self.assertEqual(self.c(r'& ".\runall.ps1"'), "prod-write")

    def test_a_quoted_path_carrying_an_ampersand_still_resolves(self):
        command = 'powershell.exe -NoProfile -Command "& \'%s\'"' % self.spacedpath
        self.assertEqual(self.c(command, tool="Bash", cwd=self.dir), "prod-write")

    def test_a_dry_run_is_gated_because_it_still_connects(self):
        self.assertEqual(self.c(r".\deploy.ps1 -WhatIf"), "prod-write")

    def test_a_read_only_script_against_prod_is_not_a_write(self):
        self.assertIsNone(self.c(r".\readonly.ps1"))

    def test_reading_a_script_is_recon_rather_than_running_it(self):
        # Recon greps and cats these files constantly and gating that would ask for a
        # production approval to read a file.
        self.assertIsNone(self.c("Get-Content deploy.ps1"))
        self.assertIsNone(self.c("grep -n usp_ deploy.ps1", tool="Bash"))
        self.assertIsNone(self.c("sed -n '1,40p' migrate.sql", tool="Bash"))

    def test_a_migration_file_alone_carries_no_host(self):
        self.assertIsNone(self.c("py -X utf8 -c \"print(1)\" migrate.sql", tool="Bash"))

    def test_a_class_inside_a_script_is_found_too(self):
        self.assertEqual(self.c("bash pusher.sh", tool="Bash"), "default-branch-push")

    def test_a_missing_script_is_not_gated(self):
        self.assertIsNone(self.c("py -X utf8 nosuchthing.py", tool="Bash"))

    def test_without_a_cwd_nothing_resolves_and_nothing_regresses(self):
        self.assertIsNone(action_class.classify("PowerShell", {"command": r".\deploy.ps1"}))

    def test_the_old_command_line_rules_still_answer(self):
        self.assertEqual(self.c('sqlcmd -S sdproddw -i migrate.sql', tool="Bash"),
                         "prod-write")
        self.assertIsNone(self.c('sqlcmd -S sdproddw -Q "SELECT 1"', tool="Bash"))


class TestFalsifierGaps(unittest.TestCase):
    r"""The seven holes an adversarial pass found in the first script-reading patch.

    Measured 2026-09-03, all against the real classify. Each of these reached a
    production write, or blocked an ordinary read, and each is now covered.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.sub = os.path.join(self.dir, "deploy dir")
        os.makedirs(self.sub)
        self.write(os.path.join(self.sub, "deploy.ps1"),
                   "$database = 'sdproddw'\nEXEC cust.usp_RunAll\n")
        self.write(os.path.join(self.dir, "runall.ps1"),
                   "$database = 'sdproddw'\nEXEC cust.usp_RunAll\n")
        self.write(os.path.join(self.dir, "bareproc.ps1"),
                   "$cn.ConnectionString = 'Server=sdproddw'\n"
                   "$cmd.CommandType = 'StoredProcedure'\n"
                   "$cmd.CommandText = 'cust.RunNightlyClose'\n")
        self.write(os.path.join(self.dir, "report.ps1"),
                   "$cn.ConnectionString = 'Server=sdproddw'\n"
                   "$cmd.CommandText = 'SELECT TOP 10 resp_code, resp_time FROM dbo.HealthLog'\n")
        self.write(os.path.join(self.dir, "deploy.js"),
                   "// Server=sdproddw\nrun('EXEC cust.usp_RunAll')\n")

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def c(self, cmd, tool="PowerShell", cwd=None):
        return action_class.classify(tool, {"command": cmd},
                                     self.dir if cwd is None else cwd)

    def test_a_cd_before_the_script_no_longer_hides_it(self):
        # One ordinary step added to the AB#94265 shape defeated the whole patch.
        self.assertEqual(self.c(r'cd "deploy dir"; .\deploy.ps1'), "prod-write")
        self.assertEqual(self.c(r'Set-Location "deploy dir"; .\deploy.ps1'), "prod-write")

    def test_a_path_held_in_a_variable_is_followed(self):
        self.assertEqual(self.c(r"$p = '.\runall.ps1'; & $p"), "prod-write")
        # Forward slashes here so the newline in this literal cannot be read as part
        # of the path, which is what a single backslash did on the first attempt.
        self.assertEqual(self.c("$p = './runall.ps1'" + "\n" + "& $p"), "prod-write")

    def test_a_stored_procedure_called_through_commandtype_is_a_write(self):
        self.assertEqual(self.c(r"& '.\bareproc.ps1'"), "prod-write")

    def test_the_windows_script_hosts_and_wsl_run_scripts_too(self):
        self.assertEqual(self.c("cscript deploy.js", tool="Bash"), "prod-write")
        self.assertEqual(self.c("wscript deploy.js", tool="Bash"), "prod-write")

    def test_the_gates_own_tests_can_still_be_run(self):
        # This file quotes sdproddw and CREATE as fixture text. Reading it as a deploy
        # meant the gate refused to let its own tests be run while it was being built.
        work = str(Path(action_class.__file__).parent)
        # The suite pins the fixture's tooling root, and the clone it runs from can stand
        # anywhere, so the folder it does stand in is made a tooling root for this test.
        roots = action_class.TOOLING_ROOTS
        action_class.TOOLING_ROOTS = (Path(work),) + tuple(roots)
        self.addCleanup(setattr, action_class, "TOOLING_ROOTS", roots)
        self.assertIsNone(action_class.classify(
            "Bash", {"command": "py -X utf8 -m pytest tests/test_action_class.py -q"}, work))
        self.assertIsNone(action_class.classify(
            "Bash", {"command": "py -X utf8 -m pytest tests -q"}, work))
        self.assertIsNone(action_class.classify(
            "Bash", {"command": "py -X utf8 action_class.py"}, work))

    def test_a_column_named_resp_code_is_not_a_stored_procedure(self):
        self.assertIsNone(action_class.classify(
            "Bash", {"command": 'sqlcmd -S prddb09 -Q "SELECT resp_code FROM dbo.Health"'}))
        self.assertIsNone(self.c(r"& '.\report.ps1'"))

    def test_the_prefixes_still_match_where_they_should(self):
        self.assertIsNotNone(action_class.PROD_MUTATION.search("EXEC cust.usp_RunAll"))
        self.assertIsNotNone(action_class.PROD_MUTATION.search("dbo.sp_who"))
        self.assertIsNone(action_class.PROD_MUTATION.search("resp_code"))
        self.assertIsNone(action_class.PROD_MUTATION.search("crisp_report"))


class TestAChainedLineIsNotReadWhole(unittest.TestCase):
    """A script in one segment no longer makes every path on the line a script (2026-10-23).

    Measured with lookups off: `py -c "print(1)" && git add x.ps1` was azure-mutate and
    `git add x.ps1` alone was None, because the whole unsplit command was re-read once any
    segment ran a script.
    """

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.spaced = os.path.join(self.dir, "Repeat Purchase Measurement & Customer Value")
        os.makedirs(self.spaced)
        self.write(os.path.join(self.dir, "mutator.ps1"),
                   "az deployment group create -g rg -f main.bicep\n")
        self.write(os.path.join(self.dir, "Deploy-CustSchema.ps1"),
                   "$server = 'ssprodnorthcentralus.database.windows.net'\n"
                   "$database = 'sdproddw'\nforeach ($f in $files) { Invoke-Batch $f }\n")
        self.write(os.path.join(self.dir, "03_purchase_procedures.sql"),
                   "CREATE OR ALTER PROCEDURE cust.usp_Load AS SELECT 1\n")
        self.write(os.path.join(self.spaced, "deploy.ps1"),
                   "$database = 'sdproddw'\nEXEC cust.usp_RunAll\n")
        self.write(os.path.join(self.spaced, "load.sql"),
                   "CREATE OR ALTER PROCEDURE cust.usp_Load AS SELECT 1\n")

    def write(self, path, text):
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text)

    def c(self, cmd, tool="Bash"):
        return action_class.classify_detail(tool, {"command": cmd}, self.dir, lookups=False)[0]

    def test_the_file_alone_is_what_the_other_segment_would_not_read(self):
        self.assertIsNone(self.c("git add mutator.ps1"))
        self.assertEqual(self.c("powershell -File mutator.ps1"), "azure-mutate")

    def test_py_c_then_git_add_of_a_script_file_is_none(self):
        self.assertIsNone(self.c('py -c "print(1)" && git add mutator.ps1'))
        self.assertIsNone(self.c('py -c "print(1)"; git add mutator.ps1'))

    def test_the_sprint_move_chained_with_a_commit_is_none(self):
        command = ('py -X utf8 -c "import ado_write; '
                   'ado_write.ensure_current_iteration(95173, \'commit\')" '
                   '&& git add mutator.ps1 && git commit -m "Step: x. AB#95173"')
        self.assertIsNone(self.c(command))

    def test_the_deploy_script_with_a_sql_argument_still_classes(self):
        self.assertEqual(self.c(r".\Deploy-CustSchema.ps1 -File 03_purchase_procedures.sql",
                                tool="PowerShell"), "prod-write")
        self.assertEqual(self.c(r"cd . && .\Deploy-CustSchema.ps1 -File "
                                "03_purchase_procedures.sql", tool="PowerShell"), "prod-write")

    def test_the_repeat_purchase_path_with_an_ampersand_still_classes(self):
        path = os.path.join(self.spaced, "deploy.ps1")
        self.assertEqual(self.c("powershell -File %s" % path), "prod-write")
        self.assertEqual(self.c("py -c \"print(1)\" && powershell -File %s" % path),
                         "prod-write")

    def test_a_script_that_names_a_deploy_script_still_classes(self):
        # The parse-check case, accepted: the script's own argument is the deploy script.
        self.assertEqual(self.c("powershell -File mutator.ps1 Deploy-CustSchema.ps1"),
                         "prod-write")

    def test_a_path_in_another_segment_after_an_ampersand_path_is_not_read(self):
        path = os.path.join(self.spaced, "load.sql")
        command = "py -c \"print(1)\" && git add mutator.ps1 && cat %s" % path
        self.assertIsNone(self.c(command))
