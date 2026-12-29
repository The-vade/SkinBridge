package net.thevade.skinbridge;

import com.google.gson.JsonObject;
import com.google.gson.JsonParser;
import com.sun.net.httpserver.HttpExchange;
import com.sun.net.httpserver.HttpServer;
import net.skinsrestorer.api.SkinsRestorer;
import net.skinsrestorer.api.SkinsRestorerProvider;
import net.skinsrestorer.api.VersionProvider;
import net.skinsrestorer.api.property.SkinIdentifier;
import net.skinsrestorer.api.property.SkinProperty;
import org.bukkit.Bukkit;
import org.bukkit.command.Command;
import org.bukkit.command.CommandSender;
import org.bukkit.entity.Player;
import org.bukkit.event.EventHandler;
import org.bukkit.event.Listener;
import org.bukkit.event.player.PlayerJoinEvent;
import org.bukkit.plugin.java.JavaPlugin;

import java.io.IOException;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.sql.SQLException;
import java.util.HexFormat;
import java.util.Locale;
import java.util.Optional;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.logging.Level;
import java.util.regex.Pattern;

public final class SkinBridgePlugin extends JavaPlugin implements Listener {
    private static final Pattern NICK_PATTERN = Pattern.compile("^[A-Za-z0-9_]{1,16}$");
    private static final Pattern TEXTURE_PATTERN = Pattern.compile("^[A-Za-z0-9+/=_-]+$");
    private static final int MAX_BODY_BYTES = 32 * 1024;

    private SkinDatabase database;
    private SkinsRestorer skinsRestorer;
    private HttpServer httpServer;
    private ExecutorService httpExecutor;

    @Override
    public void onEnable() {
        saveDefaultConfig();
        try {
            skinsRestorer = SkinsRestorerProvider.get();
            if (!VersionProvider.isCompatibleWith("15")) {
                throw new IllegalStateException("SkinsRestorer API major version 15 is required");
            }
            database = new SkinDatabase(getDataFolder().toPath().resolve("assignments.sqlite3").toString());
        } catch (Exception exception) {
            getLogger().log(Level.SEVERE, "Could not initialize SkinBridge or SkinsRestorer API", exception);
            getServer().getPluginManager().disablePlugin(this);
            return;
        }

        getServer().getPluginManager().registerEvents(this, this);
        startHttpApi();
        getLogger().info("SkinBridge enabled. HTTP API: " +
                (httpServer == null ? "disabled" : "http://" + getConfig().getString("bind-address") + ":" + getConfig().getInt("port")));
    }

    private void startHttpApi() {
        String token = getConfig().getString("api-token", "");
        if (token.isBlank() || token.startsWith("CHANGE_ME")) {
            getLogger().severe("HTTP API is disabled. Set api-token in plugins/SkinBridge/config.yml and restart.");
            return;
        }
        try {
            String host = getConfig().getString("bind-address", "127.0.0.1");
            int port = getConfig().getInt("port", 8765);
            httpServer = HttpServer.create(new InetSocketAddress(host, port), 16);
            httpServer.createContext("/", this::handleHttp);
            httpExecutor = Executors.newFixedThreadPool(2, runnable -> {
                Thread thread = new Thread(runnable, "SkinBridge-HTTP");
                thread.setDaemon(true);
                return thread;
            });
            httpServer.setExecutor(httpExecutor);
            httpServer.start();
        } catch (IOException exception) {
            getLogger().log(Level.SEVERE, "Could not start SkinBridge HTTP API", exception);
        }
    }

    private void handleHttp(HttpExchange exchange) throws IOException {
        try {
            String path = exchange.getRequestURI().getPath();
            if ("GET".equalsIgnoreCase(exchange.getRequestMethod()) && "/health".equals(path)) {
                send(exchange, 200, "{\"status\":\"ok\"}");
                return;
            }
            if (!"POST".equalsIgnoreCase(exchange.getRequestMethod())) {
                send(exchange, 405, "{\"error\":\"method_not_allowed\"}");
                return;
            }
            if (!authorized(exchange)) {
                send(exchange, 401, "{\"error\":\"unauthorized\"}");
                return;
            }
            byte[] body = exchange.getRequestBody().readNBytes(MAX_BODY_BYTES + 1);
            if (body.length > MAX_BODY_BYTES) {
                send(exchange, 413, "{\"error\":\"request_too_large\"}");
                return;
            }
            JsonObject json = JsonParser.parseString(new String(body, StandardCharsets.UTF_8)).getAsJsonObject();
            String nickname = stringField(json, "nickname");
            if (!NICK_PATTERN.matcher(nickname).matches()) {
                send(exchange, 400, "{\"error\":\"invalid_nickname\"}");
                return;
            }

            if ("/v1/skins/apply".equals(path)) {
                String value = stringField(json, "value");
                String signature = stringField(json, "signature");
                if (value.length() > 8192 || signature.length() > 8192 ||
                        !TEXTURE_PATTERN.matcher(value).matches() ||
                        !TEXTURE_PATTERN.matcher(signature).matches()) {
                    send(exchange, 400, "{\"error\":\"invalid_texture_property\"}");
                    return;
                }
                applySkin(nickname, value, signature);
                send(exchange, 202, "{\"status\":\"accepted\",\"nickname\":\"" + nickname + "\"}");
                return;
            }
            if ("/v1/skins/reset".equals(path)) {
                resetSkin(nickname);
                send(exchange, 202, "{\"status\":\"reset_queued\",\"nickname\":\"" + nickname + "\"}");
                return;
            }
            send(exchange, 404, "{\"error\":\"not_found\"}");
        } catch (IllegalStateException | IllegalArgumentException exception) {
            send(exchange, 400, "{\"error\":\"invalid_json\"}");
        } catch (Exception exception) {
            getLogger().log(Level.WARNING, "SkinBridge API request failed", exception);
            send(exchange, 500, "{\"error\":\"internal_error\"}");
        } finally {
            exchange.close();
        }
    }

    private boolean authorized(HttpExchange exchange) {
        String configured = getConfig().getString("api-token", "");
        String header = exchange.getRequestHeaders().getFirst("Authorization");
        if (header == null || !header.startsWith("Bearer ")) return false;
        byte[] expected = configured.getBytes(StandardCharsets.UTF_8);
        byte[] supplied = header.substring(7).getBytes(StandardCharsets.UTF_8);
        return MessageDigest.isEqual(expected, supplied);
    }

    private String stringField(JsonObject json, String name) {
        if (!json.has(name) || !json.get(name).isJsonPrimitive()) {
            throw new IllegalArgumentException("Missing field: " + name);
        }
        return json.get(name).getAsString();
    }

    private void applySkin(String nickname, String value, String signature) throws SQLException {
        String skinId = customSkinId(nickname);
        SkinProperty property = SkinProperty.of(value, signature);
        skinsRestorer.getSkinStorage().setCustomSkinData(skinId, property);
        database.save(nickname, skinId);

        Optional<SkinDatabase.Assignment> assignment = database.find(nickname);
        UUID knownUuid = assignment.map(SkinDatabase.Assignment::playerUuid).orElse(null);
        if (knownUuid != null) {
            skinsRestorer.getPlayerStorage().setSkinIdOfPlayer(knownUuid, SkinIdentifier.ofCustom(skinId));
        }

        Bukkit.getScheduler().runTask(this, () -> {
            Player player = Bukkit.getPlayerExact(nickname);
            if (player == null) return;
            Bukkit.getScheduler().runTaskAsynchronously(this, () -> {
                try {
                    database.setPlayerUuid(nickname, player.getUniqueId());
                    skinsRestorer.getPlayerStorage().setSkinIdOfPlayer(
                            player.getUniqueId(), SkinIdentifier.ofCustom(skinId));
                    Bukkit.getScheduler().runTask(this, () -> {
                        if (!player.isOnline()) return;
                        try {
                            skinsRestorer.getSkinApplier(Player.class)
                                    .applySkin(player, SkinIdentifier.ofCustom(skinId));
                        } catch (RuntimeException exception) {
                            getLogger().log(Level.WARNING, "Could not apply skin to " + nickname, exception);
                        }
                    });
                } catch (RuntimeException exception) {
                    getLogger().log(Level.WARNING, "Could not save player skin selection for " + nickname, exception);
                }
            });
        });
    }

    private void resetSkin(String nickname) throws SQLException {
        Optional<SkinDatabase.Assignment> removed = database.delete(nickname);
        if (removed.isEmpty()) return;
        SkinDatabase.Assignment assignment = removed.get();

        Bukkit.getScheduler().runTask(this, () -> {
            Player onlinePlayer = Bukkit.getPlayerExact(nickname);
            UUID targetUuid = onlinePlayer != null ? onlinePlayer.getUniqueId() : assignment.playerUuid();
            Bukkit.getScheduler().runTaskAsynchronously(this, () -> {
                if (targetUuid != null) {
                    skinsRestorer.getPlayerStorage().removeSkinIdOfPlayer(targetUuid);
                }
                skinsRestorer.getSkinStorage().removeSkinData(
                        SkinIdentifier.ofCustom(assignment.skinId()));
                if (onlinePlayer != null) {
                    Bukkit.getScheduler().runTask(this, () -> {
                        if (!onlinePlayer.isOnline()) return;
                        try {
                            skinsRestorer.getSkinApplier(Player.class).applySkin(onlinePlayer);
                        } catch (Exception exception) {
                            getLogger().log(Level.WARNING, "Could not restore default skin for " + nickname, exception);
                        }
                    });
                }
            });
        });
    }

    private void applySavedSkinOnJoin(Player player) {
        Bukkit.getScheduler().runTaskAsynchronously(this, () -> {
            try {
                Optional<SkinDatabase.Assignment> assignment = database.find(player.getName());
                if (assignment.isEmpty()) return;
                SkinIdentifier identifier = SkinIdentifier.ofCustom(assignment.get().skinId());
                database.setPlayerUuid(player.getName(), player.getUniqueId());
                skinsRestorer.getPlayerStorage().setSkinIdOfPlayer(player.getUniqueId(), identifier);
                Bukkit.getScheduler().runTask(this, () -> {
                    if (!player.isOnline()) return;
                    try {
                        skinsRestorer.getSkinApplier(Player.class).applySkin(player, identifier);
                    } catch (RuntimeException exception) {
                        getLogger().log(Level.WARNING, "Could not apply saved skin for " + player.getName(), exception);
                    }
                });
            } catch (Exception exception) {
                getLogger().log(Level.WARNING, "Could not load saved skin for " + player.getName(), exception);
            }
        });
    }

    private String customSkinId(String nickname) {
        try {
            byte[] hash = MessageDigest.getInstance("SHA-256")
                    .digest(nickname.toLowerCase(Locale.ROOT).getBytes(StandardCharsets.UTF_8));
            return "sb_" + HexFormat.of().formatHex(hash).substring(0, 24);
        } catch (NoSuchAlgorithmException exception) {
            throw new IllegalStateException(exception);
        }
    }

    private void send(HttpExchange exchange, int status, String body) throws IOException {
        byte[] bytes = body.getBytes(StandardCharsets.UTF_8);
        exchange.getResponseHeaders().set("Content-Type", "application/json; charset=utf-8");
        exchange.getResponseHeaders().set("Cache-Control", "no-store");
        exchange.sendResponseHeaders(status, bytes.length);
        exchange.getResponseBody().write(bytes);
    }

    @EventHandler
    public void onPlayerJoin(PlayerJoinEvent event) {
        applySavedSkinOnJoin(event.getPlayer());
    }

    @Override
    public boolean onCommand(CommandSender sender, Command command, String label, String[] args) {
        if (args.length == 1 && args[0].equalsIgnoreCase("status")) {
            sender.sendMessage("SkinBridge: enabled; HTTP API " + (httpServer == null ? "disabled" : "running"));
            sender.sendMessage("SkinsRestorer API: " + skinsRestorer.getVersion());
            return true;
        }
        sender.sendMessage("Usage: /skinbridge status");
        return true;
    }

    @Override
    public void onDisable() {
        if (httpServer != null) httpServer.stop(1);
        if (httpExecutor != null) httpExecutor.shutdownNow();
        if (database != null) {
            try {
                database.close();
            } catch (SQLException exception) {
                getLogger().log(Level.WARNING, "Could not close SkinBridge database", exception);
            }
        }
    }
}
