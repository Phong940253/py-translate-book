# Back up existing credentials
$dir = "$env:USERPROFILE\.free-pi\agent"
Copy-Item "$dir\credentials.json" "$dir\credentials.json.bak"

# Remove the original credential file
Remove-Item "$dir\credentials.json"

# Start FreePi again
npx free-pi-cli@latest