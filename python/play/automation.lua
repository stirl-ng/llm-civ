-- Starts a modded game with no clicks. civ.py fills in the settings, puts this file in
-- <Civ V>\Assets\Automation, and starts Civ V with "-Automation LlmCiv.lua".
-- Output goes to Lua.log, and civ.py passes the lines that start with "LLMCIV" on.

local MOD_ID = "d1b6328c-ff44-4b0d-aad7-c657f83610cd" -- (1) Community Patch
local SETTLE_SECONDS = 3 -- the front end needs a moment after it (re)builds its screens
local SETTINGS = --[[SETTINGS]] {}

local function log(text) print("LLMCIV " .. text) end

-- The API tables (Modding, UI, PreGame) live in the environments of the front-end screens.
local function screens(name)
	local found = {}
	for _, env in pairs(debug.getregistry()._LOADED._G.Threads) do
		if env.StateName == name then table.insert(found, env) end
	end
	return found
end

-- The main menu calls Modding.ActivateDLC each time it shows, and that turns the mods off again.
local function keepModsOn()
	for _, menu in ipairs(screens("MainMenu")) do
		menu.Modding = setmetatable({ ActivateDLC = function() end }, { __index = menu.Modding })
	end
end

local function activateMod(front)
	local version = front.Modding.GetLatestInstalledModVersion(MOD_ID)
	if not version or version == -1 then error("the Community Patch mod is not installed") end
	-- Civ V remembers enabled mods between launches. Only this mod may be on, so that runs compare.
	for _, mod in ipairs(front.Modding.GetEnabledModsByActivationOrder()) do
		if mod.ModID ~= MOD_ID then front.Modding.DisableMod(mod.ModID, mod.Version) end
	end
	front.Modding.EnableMod(MOD_ID, version)
	log("activating the mod, version " .. version)
	front.Modding.ActivateEnabledMods()
end

local function loadSave(front)
	local wanted = string.lower(SETTINGS.save)
	for _, autosaves in ipairs({ false, true }) do
		local files = {}
		front.UI.SaveFileList(files, front.GameTypes.GAME_SINGLE_PLAYER, autosaves, true)
		for _, file in ipairs(files) do
			if string.lower(file):match("[^\\/]*$") == wanted then
				log("loading " .. file)
				Events.PlayerChoseToLoadGame(file, false)
				return
			end
		end
	end
	error("no modded save is named " .. SETTINGS.save)
end

local function mapScript(db, name)
	for row in db.MapScripts() do
		if string.lower(row.FileName):match("([^\\/]*)%.lua$") == string.lower(name) then return row.FileName end
	end
	error("there is no map script named " .. name)
end

local function newGame(front)
	local db, pre = front.GameInfo or GameInfo, front.PreGame or PreGame
	local function id(tableName, key)
		local row = db[tableName][key]
		if not row then error(key .. " is not in " .. tableName) end
		return row.ID
	end
	pre.SetRandomWorldSize(false)
	pre.SetWorldSize(id("Worlds", SETTINGS.world))
	if SETTINGS.map then
		pre.SetRandomMapScript(false)
		pre.SetMapScript(mapScript(db, SETTINGS.map))
	end
	pre.SetNumMinorCivs(SETTINGS.city_states)
	pre.SetGameSpeed(id("GameSpeeds", SETTINGS.speed))
	pre.SetHandicap(0, id("HandicapInfos", SETTINGS.difficulty))
	for row in db.Victories() do pre.SetVictory(row.ID, true) end
	for seat = 0, SETTINGS.players - 1 do
		pre.SetCivilization(seat, seat == 0 and SETTINGS.civ and id("Civilizations", SETTINGS.civ) or -1)
	end

	local slots = {}
	for seat = 1, 22 do slots[seat] = seat == 1 and 1 or seat <= SETTINGS.players and 2 or 0 end
	Automation.SetGameCoreInit({
		worldSize = id("Worlds", SETTINGS.world),
		climate = id("Climates", "CLIMATE_TEMPERATE"),
		seaLevel = id("SeaLevels", "SEALEVEL_MEDIUM"),
		era = id("Eras", "ERA_ANCIENT"),
		slot = slots,
		autorunTurnDelay = 0,
	})
	log("starting a new game")
	Events.SerialEventStartGame(0)
end

-- AfterModsActivate fires once for the plain game and again when the mod is on. Each time, wait for
-- the front end to settle and take the next step.
local steps = { activateMod, SETTINGS.save and loadSave or newGame }
local due

local function onEndFrame()
	if not due or os.time() < due then return end
	due = nil
	local step = table.remove(steps, 1)
	if #steps == 0 then Automation.SetEventFunction("EndFrame", nil) end
	local front = screens("FrontEnd")[1]
	local ok, problem = pcall(function() step(front or error("the front end is not there")) end)
	if not ok then
		Automation.SetEventFunction("EndFrame", nil)
		steps = {}
		log("FAILED: " .. tostring(problem))
	end
end

Events.AfterModsActivate.Add(function()
	if #steps < 2 then keepModsOn() end
	if #steps > 0 and not due then
		due = os.time() + SETTLE_SECONDS
		Automation.SetEventFunction("EndFrame", onEndFrame)
	end
end)

log("automation script loaded")
