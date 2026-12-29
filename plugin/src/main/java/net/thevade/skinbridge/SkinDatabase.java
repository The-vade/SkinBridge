package net.thevade.skinbridge;

import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.Locale;
import java.util.Optional;
import java.util.UUID;

final class SkinDatabase implements AutoCloseable {
    record Assignment(String nickname, String skinId, UUID playerUuid) {}

    private final Connection connection;

    SkinDatabase(String filePath) throws SQLException {
        this.connection = DriverManager.getConnection("jdbc:sqlite:" + filePath);
        try (Statement statement = connection.createStatement()) {
            statement.executeUpdate("""
                CREATE TABLE IF NOT EXISTS skin_assignments (
                    nickname_key TEXT PRIMARY KEY,
                    nickname TEXT NOT NULL,
                    skin_id TEXT NOT NULL,
                    player_uuid TEXT
                )
                """);
        }
    }

    synchronized void save(String nickname, String skinId) throws SQLException {
        String key = nickname.toLowerCase(Locale.ROOT);
        try (PreparedStatement ps = connection.prepareStatement("""
                INSERT INTO skin_assignments(nickname_key, nickname, skin_id)
                VALUES(?, ?, ?)
                ON CONFLICT(nickname_key) DO UPDATE SET
                    nickname = excluded.nickname,
                    skin_id = excluded.skin_id
                """)) {
            ps.setString(1, key);
            ps.setString(2, nickname);
            ps.setString(3, skinId);
            ps.executeUpdate();
        }
    }

    synchronized Optional<Assignment> find(String nickname) throws SQLException {
        try (PreparedStatement ps = connection.prepareStatement(
                "SELECT nickname, skin_id, player_uuid FROM skin_assignments WHERE nickname_key = ?")) {
            ps.setString(1, nickname.toLowerCase(Locale.ROOT));
            try (ResultSet rs = ps.executeQuery()) {
                if (!rs.next()) return Optional.empty();
                String uuid = rs.getString("player_uuid");
                return Optional.of(new Assignment(
                        rs.getString("nickname"),
                        rs.getString("skin_id"),
                        uuid == null ? null : UUID.fromString(uuid)
                ));
            }
        }
    }

    synchronized void setPlayerUuid(String nickname, UUID uuid) throws SQLException {
        try (PreparedStatement ps = connection.prepareStatement(
                "UPDATE skin_assignments SET player_uuid = ? WHERE nickname_key = ?")) {
            ps.setString(1, uuid.toString());
            ps.setString(2, nickname.toLowerCase(Locale.ROOT));
            ps.executeUpdate();
        }
    }

    synchronized Optional<Assignment> delete(String nickname) throws SQLException {
        Optional<Assignment> existing = find(nickname);
        try (PreparedStatement ps = connection.prepareStatement(
                "DELETE FROM skin_assignments WHERE nickname_key = ?")) {
            ps.setString(1, nickname.toLowerCase(Locale.ROOT));
            ps.executeUpdate();
        }
        return existing;
    }

    @Override
    public synchronized void close() throws SQLException {
        connection.close();
    }
}
