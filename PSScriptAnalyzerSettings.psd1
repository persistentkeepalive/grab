# PSScriptAnalyzer settings for windows\*.ps1 (CI: the lint job).
@{
    Severity     = @('Error', 'Warning')
    ExcludeRules = @(
        # interactive installers: coloured progress for the person watching
        'PSAvoidUsingWriteHost',
        # install.ps1 keeps -Edge and -Brave so older command lines still work
        'PSReviewUnusedParameter',
        # Update-SessionPath only refreshes this window's PATH
        'PSUseShouldProcessForStateChangingFunctions',
        # the one empty catch says why failing there is fine
        'PSAvoidUsingEmptyCatchBlock'
    )
}
