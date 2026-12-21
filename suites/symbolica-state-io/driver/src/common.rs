//! Deterministic GammaLoop-like symbol tables and registry digests.

use std::borrow::Cow;

use sha2::{Digest, Sha256};
use symbolica::atom::{NamespacedSymbol, Symbol, SymbolAttribute, SymbolBuilder};
use symbolica::state::State;

/// One registered symbol: its full name, attributes, tags and aliases.
pub struct Spec {
    pub name: String,
    pub attributes: &'static [SymbolAttribute],
    pub tags: Vec<String>,
    pub aliases: Vec<String>,
}

/// The `index`-th symbol of the table. The mixture follows the symbols a
/// GammaLoop state carries: Spenso metrics and Levi-Civita tensors, Idenso
/// traces, loop/external momenta and propagator denominators tagged by
/// GammaLoop, model couplings and masses, and a majority of plain variables.
pub fn spec(index: usize) -> Spec {
    use SymbolAttribute::*;
    let plain = |name: String| Spec { name, attributes: &[], tags: vec![], aliases: vec![] };
    match index % 16 {
        0 => Spec { name: format!("spenso::g{index}"), attributes: &[Symmetric], tags: vec![], aliases: vec![] },
        1 => Spec {
            name: format!("gammalooprs::Q{index}"),
            attributes: &[],
            tags: vec!["gammalooprs::momentum".into()],
            aliases: vec![],
        },
        2 => Spec { name: format!("spenso::eps{index}"), attributes: &[Antisymmetric], tags: vec![], aliases: vec![] },
        3 => Spec {
            name: format!("gammalooprs::den{index}"),
            attributes: &[Linear],
            tags: vec!["gammalooprs::propagator".into(), "gammalooprs::denominator".into()],
            aliases: vec![],
        },
        4 => plain(format!("sm::GC_{index}")),
        5 => Spec { name: format!("sm::M{index}"), attributes: &[Real, Positive, Scalar], tags: vec![], aliases: vec![] },
        6 => Spec { name: format!("idenso::tr{index}"), attributes: &[Cyclesymmetric], tags: vec![], aliases: vec![] },
        7 => Spec {
            name: format!("gammalooprs::P{index}"),
            attributes: &[Real],
            tags: vec!["gammalooprs::external".into()],
            aliases: vec![format!("gammalooprs::p_ext{index}")],
        },
        _ => plain(format!("gammalooprs::x{index}")),
    }
}

fn namespaced(name: &str) -> NamespacedSymbol {
    NamespacedSymbol::parse(name)
}

/// Register the first `count` symbols of the table, in order.
pub fn register(count: usize) -> Vec<Symbol> {
    (0..count)
        .map(|index| {
            let spec = spec(index);
            let mut builder = SymbolBuilder::new(namespaced(&spec.name));
            if !spec.attributes.is_empty() {
                builder = builder.with_attributes(Cow::Borrowed(spec.attributes));
            }
            if !spec.tags.is_empty() {
                builder = builder.with_tags(&spec.tags);
            }
            if !spec.aliases.is_empty() {
                builder = builder.with_aliases(&spec.aliases);
            }
            builder.build().unwrap_or_else(|error| panic!("cannot register {}: {error}", spec.name))
        })
        .collect()
}

/// Check that the first `count` table symbols exist with their attributes,
/// tags and aliases; returns how many were found intact.
pub fn verify(count: usize) -> Result<usize, String> {
    for index in 0..count {
        let spec = spec(index);
        let symbol = Symbol::get_symbol(namespaced(&spec.name)).ok_or_else(|| format!("{} is missing", spec.name))?;
        let mut attributes = symbol.get_attributes();
        let mut expected = spec.attributes.to_vec();
        attributes.sort_by_key(|a| format!("{a:?}"));
        expected.sort_by_key(|a| format!("{a:?}"));
        if attributes != expected {
            return Err(format!("{} has attributes {attributes:?}, expected {expected:?}", spec.name));
        }
        if symbol.get_tags() != spec.tags.as_slice() {
            return Err(format!("{} has tags {:?}", spec.name, symbol.get_tags()));
        }
        if symbol.get_aliases() != spec.aliases.as_slice() {
            return Err(format!("{} has aliases {:?}", spec.name, symbol.get_aliases()));
        }
        for alias in &spec.aliases {
            if Symbol::get_symbol(namespaced(alias)) != Some(symbol) {
                return Err(format!("alias {alias} does not resolve to {}", spec.name));
            }
        }
    }
    Ok(count)
}

/// SHA-256 over every registered symbol in id order: id, name, namespace,
/// attributes, tags and aliases. Equal digests mean equal registries.
pub fn registry_digest() -> (usize, String) {
    let mut hasher = Sha256::new();
    let mut symbols = 0usize;
    for (symbol, name) in State::symbol_iter() {
        symbols += 1;
        let line = format!(
            "{}\t{name}\t{}\t{:?}\t{:?}\t{:?}\n",
            symbol.get_id(),
            symbol.get_namespace(),
            symbol.get_attributes(),
            symbol.get_tags(),
            symbol.get_aliases()
        );
        hasher.update(line.as_bytes());
    }
    (symbols, hex(&hasher.finalize()))
}

pub fn sha256(bytes: &[u8]) -> String {
    hex(&Sha256::digest(bytes))
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// `key=value` lines; blank lines and `#` comments are ignored.
pub fn read_case(path: &str, keys: &[&str]) -> Result<Vec<usize>, String> {
    let text = std::fs::read_to_string(path).map_err(|e| format!("cannot read {path}: {e}"))?;
    let mut values = std::collections::BTreeMap::new();
    for line in text.lines().map(str::trim).filter(|l| !l.is_empty() && !l.starts_with('#')) {
        let (key, value) = line.split_once('=').ok_or(format!("invalid line {line:?}"))?;
        let value: usize = value.trim().parse().map_err(|_| format!("invalid value in {line:?}"))?;
        if !keys.contains(&key.trim()) || values.insert(key.trim().to_owned(), value).is_some() {
            return Err(format!("unknown or duplicate key {key:?}"));
        }
    }
    keys.iter()
        .map(|key| values.get(*key).copied().ok_or(format!("missing {key}")))
        .collect()
}
