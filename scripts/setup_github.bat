@echo off
setlocal
cd /d "%~dp0.."

echo =======================================================
echo  Voice Media Ducker - GitHub Repository Setup Helper
echo =======================================================
echo.

:: Check if git is initialized
if not exist ".git" (
    echo Initializing local Git repository...
    git init
    git branch -M main
)

echo Checking repository status...
git status -s

echo.
set /p REPO_URL="Enter your GitHub remote URL (e.g., https://github.com/username/voice-media-ducker.git) or press Enter to skip: "

if not "%REPO_URL%"=="" (
    git remote remove origin 2>nul
    git remote add origin %REPO_URL%
    echo Added remote: %REPO_URL%
    echo Pushing main branch to GitHub...
    git push -u origin main
    if %errorlevel% equ 0 (
        echo.
        echo [SUCCESS] Successfully pushed to GitHub!
    ) else (
        echo.
        echo [NOTICE] Push failed. If authentication is needed, run: gh auth login
        echo Then try running this script again.
    )
) else (
    echo.
    echo If you want to create a new repository using the GitHub CLI, run:
    echo   gh auth login
    echo   gh repo create voice-media-ducker --public --source=. --remote=origin --push
)

echo.
pause
