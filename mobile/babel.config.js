/* eslint-disable eslint-plugin/require-meta-schema, eslint-plugin/prefer-message-ids, eslint-plugin/require-meta-type, eslint-plugin/prefer-object-rule -- this is a Babel config file, not an ESLint plugin rule */
module.exports = (api) => {
  api.cache(true);
  return {
    presets: ["babel-preset-expo"],
  };
};
